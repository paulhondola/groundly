"""The map and the bank as data files, and back.

Each file holds one JSON object a line, rows in id order. `map/topics.jsonl` and
`questions/questions.jsonl` start with `{"highest_id": n}`, the highest id ever given; a subject
that never gave one writes an empty file. Loading reads a stranger's files: it runs the gates'
structural checks, never their searches, and one fault refuses everything. No message quotes text
from a line."""

import json
import math
import re
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from groundly_contracts.rag import HANDLE_PATTERN

from groundly_server.modules.grounding.domain import (
    MAX_SOURCES,
    MAX_TOPICS,
    Option,
    QuestionDraft,
    TopicDraft,
    clean,
    clean_question,
    same_text,
    structural_fault,
    structural_rejections,
)
from groundly_server.modules.grounding.ports import (
    BankStore,
    Row,
    TransferSnapshot,
    TransferStore,
    TransferWriter,
)
from groundly_server.modules.subjects import InvalidSourceName, SourceName

_BATCH = 500
_MAX_LINE = 4 * 2**20
_MAX_ID = 2**31 - 1
_MAX_TEXT, _MAX_SHORT = 100_000, 100
_HANDLE = re.compile(HANDLE_PATTERN)
_SHA256 = re.compile(r"[0-9a-f]{64}")


class UnexportableEvidence(ValueError):
    """Stored evidence that `load` would refuse; it names up to 10 of its files."""

    def __init__(self, paths: Sequence[str]) -> None:
        super().__init__(
            f"stored evidence holds a name or passage import refuses, for {', '.join(paths[:10])}"
        )


class InvalidMapData(ValueError):
    def __init__(self, file: str, line: int, cause: str) -> None:
        super().__init__(f"{file}, line {line}: {cause}")


@dataclass(frozen=True)
class MapCounts:
    topics: int
    questions: int


@dataclass(frozen=True)
class Citation:
    """A stored passage that is current, under the handle the listed revision gives it."""

    handle: str
    source: str
    relative_path: str
    sha256: str
    text: str
    page: int | None


def _write(folder: Path, name: str, rows: Iterable[Row], highest: int = 0) -> int:
    """The number of rows written, the header aside."""
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("wb") as out:

        def line(row: Row) -> None:
            text = json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False)
            out.write(text.encode() + b"\n")

        if highest:
            line({"highest_id": highest})
        for row in rows:
            line(row)
            count += 1
    return count


def _importable(rows: Iterable[Row], refused: set[str]) -> Iterator[Row]:
    """The rows as they are, noting the files of those the reader's own check would refuse. Old
    evidence can cite a file no bundle lists, so the manifest's check never sees its name."""
    for row in rows:
        try:
            _EVIDENCE(row)
        except ValueError:
            refused.add(f"{row['source']}/{row['relative_path']}")
        yield row


def _dump(snapshot: TransferSnapshot | None, folder: Path, parts: Sequence[str]) -> MapCounts:
    counts = {"map": 0, "questions": 0}
    refused: set[str] = set()
    for part, rows_name, table in (
        ("map", "topics", "topics"),
        ("questions", "questions", "questions"),
    ):
        if part not in parts:
            continue
        rows: Iterable[Row] = ()
        evidence: Iterable[Row] = ()
        highest = 0
        if snapshot is not None:
            rows = snapshot.topics() if table == "topics" else snapshot.questions()
            evidence = snapshot.evidence(table)
            highest = snapshot.highest_id(table)
        counts[part] = _write(folder, f"{part}/{rows_name}.jsonl", rows, highest)
        _write(folder, f"{part}/evidence.jsonl", _importable(evidence, refused))
    if refused:
        raise UnexportableEvidence(sorted(refused))
    return MapCounts(counts["map"], counts["questions"])


# A check takes a value from a line and gives it back as stored, or raises ValueError.
Check = Callable[[Any], Any]


def _int(low: int = 0, high: int = _MAX_ID) -> Check:
    def check(value: Any) -> int:
        # bool compares equal to integers, so the type itself is checked
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"must be a whole number from {low} to {high}")
        return value

    return check


def _str(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("must be text")  # noqa: TRY004 - one refusal type
    try:
        value.encode()
    except UnicodeEncodeError:
        raise ValueError("is not valid UTF-8") from None
    return value


def _sized(limit: int) -> Check:
    def check(value: Any) -> str:
        if not 0 < len(_str(value)) <= limit:
            raise ValueError(f"must be 1 to {limit} characters")
        return value

    return check


def _matching(pattern: re.Pattern[str], what: str) -> Check:
    def check(value: Any) -> str:
        if not pattern.fullmatch(_str(value)):
            raise ValueError(f"must be {what}")
        return value

    return check


def _optional(inner: Check) -> Check:
    return lambda value: None if value is None else inner(value)


def _list(inner: Check) -> Check:
    def check(value: Any) -> list[Any]:
        if not isinstance(value, list):
            raise ValueError("must be a list")  # noqa: TRY004 - one refusal type
        return [inner(item) for item in value]

    return check


def _bool(value: Any) -> bool:
    if type(value) is not bool:
        raise ValueError("must be true or false")
    return value


def _score(value: Any) -> float:
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:  # an integer no float holds
        finite = False
    if not finite:
        raise ValueError("must be a finite number")
    return float(value)


def _source(value: Any) -> str:
    try:
        return SourceName.parse(_str(value))
    except InvalidSourceName:
        raise ValueError("is not a valid source name") from None


def _relative_path(value: Any) -> str:
    path = _str(value)
    if "\\" in path or "\0" in path or any(s in ("", ".", "..") for s in path.split("/")):
        raise ValueError("is not a relative path")
    return path


def _object(fields: Mapping[str, Check]) -> Check:
    def check(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("must be a JSON object")  # noqa: TRY004 - one refusal type
        if not value.keys() <= fields.keys():
            raise ValueError("has an unknown key")
        found = {}
        for name, inner in fields.items():
            if name not in value:
                raise ValueError(f"has no {name!r}")
            try:
                found[name] = inner(value[name])
            except ValueError as e:
                raise ValueError(f"{name}: {e}") from None
        return found

    return check


_sha256 = _matching(_SHA256, "64 lowercase hex characters")
_handle = _matching(_HANDLE, "16 lowercase hex characters")
_HEADER = _object({"highest_id": _int()})
_TOPIC = _object(
    {
        "id": _int(1),
        "parent_id": _optional(_int(1)),
        "position": _int(),
        "title": _str,
        "summary": _str,
        "evidence": _list(_object({"handle": _handle, "score": _score})),
    }
)
_QUESTION = _object(
    {
        "id": _int(1),
        "topic_id": _int(1),
        "kind": _str,
        "stem": _str,
        "code": _optional(_str),
        "reference_answer": _optional(_str),
        "created_at": _sized(_MAX_SHORT),
        "options": _list(_object({"text": _str, "correct": _bool})),
        "evidence": _list(_handle),
    }
)
_EVIDENCE = _object(
    {
        "handle": _handle,
        "source": _source,
        "relative_path": _relative_path,
        "sha256": _sha256,
        "page": _optional(_int(1)),
        "heading_path": _optional(_str),
        "text": _sized(_MAX_TEXT),
        "profile": _sized(_MAX_SHORT),
        "created_at": _sized(_MAX_SHORT),
        "confirmation": _optional(
            _object({"sha256": _sha256, "page": _optional(_int(1)), "handle": _handle})
        ),
    }
)


@dataclass(frozen=True)
class _Line:
    """One line of one data file, and where it is."""

    file: str
    number: int
    raw: bytes

    def place(self) -> "_Line":
        """This line without its bytes, for a refusal made after the file is read."""
        return replace(self, raw=b"")

    def refuse(self, cause: str) -> InvalidMapData:
        return InvalidMapData(self.file, self.number, cause)

    def read(self, shape: Check) -> Any:
        if len(self.raw) > _MAX_LINE:
            raise self.refuse(f"the line is over {_MAX_LINE // 2**20} MiB")
        try:
            value = json.loads(self.raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise self.refuse("not JSON Groundly can read") from None
        try:
            return shape(value)
        except ValueError as e:
            raise self.refuse(str(e)) from None


def _lines(folder: Path, name: str) -> Iterator[_Line]:
    with (folder / name).open("rb") as data:
        number = 0
        while raw := data.readline(_MAX_LINE + 1):
            number += 1
            yield _Line(name, number, raw)


def _rows(folder: Path, name: str, shape: Check) -> Iterator[tuple[_Line, dict[str, Any]]]:
    """The rows of a file that starts with the highest id ever given: each id once, none above
    it. An empty file has no rows."""
    lines = _lines(folder, name)
    first = next(lines, None)
    highest = 0 if first is None else first.read(_HEADER)["highest_id"]
    seen: set[int] = set()
    for line in lines:
        row = line.read(shape)
        if row["id"] in seen:
            raise line.refuse(f"id {row['id']} is used twice")
        if row["id"] > highest:
            raise line.refuse(f"id {row['id']} is above the highest id ever given, {highest}")
        seen.add(row["id"])
        yield line, row


def _highest(folder: Path, name: str) -> int:
    first = next(_lines(folder, name), None)
    return 0 if first is None else first.read(_HEADER)["highest_id"]


def _read_topics(folder: Path) -> dict[int, tuple[_Line, dict[str, Any]]]:
    topics: dict[int, tuple[_Line, dict[str, Any]]] = {}
    for line, row in _rows(folder, "map/topics.jsonl", _TOPIC):
        if len(topics) >= MAX_TOPICS:
            raise line.refuse(f"the map has more than {MAX_TOPICS} topics")
        (draft,) = clean((TopicDraft(row["title"], row["summary"]),))
        if rejections := structural_rejections((draft,), ()):
            raise line.refuse(rejections[0].detail)
        cited = [c["handle"] for c in row["evidence"]]
        if not 1 <= len(cited) <= MAX_SOURCES or len(set(cited)) != len(cited):
            raise line.refuse(f"a topic cites 1 to {MAX_SOURCES} different passages")
        topics[row["id"]] = line.place(), row | {"title": draft.title, "summary": draft.summary}
    # Two levels only, which also leaves no room for a cycle.
    for line, row in topics.values():
        if (parent := row["parent_id"]) is None:
            continue
        if parent not in topics:
            raise line.refuse(f"parent {parent} is not a topic of this map")
        if topics[parent][1]["parent_id"] is not None:
            raise line.refuse("a subtopic cannot have subtopics of its own")
    return topics


def _load(writer: TransferWriter, folder: Path, parts: Sequence[str]) -> MapCounts:
    topics = _read_topics(folder) if "map" in parts else {}
    # A parent goes in before its subtopics, whatever their ids.
    for _, row in sorted(topics.values(), key=lambda t: t[1]["parent_id"] is not None):
        writer.topic({k: v for k, v in row.items() if k != "evidence"})
    cited: dict[str, _Line] = {}  # handle -> the first line that cites it
    for line, row in topics.values():
        for c in row["evidence"]:
            cited.setdefault(c["handle"], line)

    # The bank's own limit of questions a topic also bounds how many are read here.
    links: list[tuple[int, tuple[str, ...]]] = []
    if "questions" in parts:
        parents = {row["parent_id"] for _, row in topics.values()}
        stems: dict[int, set[str]] = {}
        for line, row in _rows(folder, "questions/questions.jsonl", _QUESTION):
            topic = row["topic_id"]
            if topic not in topics or topic in parents:
                raise line.refuse(f"topic {topic} is not a topic without subtopics")
            draft = clean_question(
                QuestionDraft(
                    row["kind"],
                    row["stem"],
                    row["code"],
                    tuple(Option(o["text"], o["correct"]) for o in row["options"]),
                    row["reference_answer"],
                    tuple(row["evidence"]),
                )
            )
            held = stems.setdefault(topic, set())
            if fault := structural_fault(draft, held, len(held)):
                # that one detail quotes the line
                unknown = fault.reason == "unknown_kind"
                raise line.refuse("unknown question kind" if unknown else fault.detail)
            held.add(same_text(draft.stem))
            writer.question(
                {
                    "id": row["id"],
                    "topic_id": topic,
                    "kind": draft.kind,
                    "stem": draft.stem,
                    "code": draft.code,
                    "reference_answer": draft.reference_answer,
                    "created_at": row["created_at"],
                    "options": [{"text": o.text, "correct": o.correct} for o in draft.options],
                }
            )
            links.append((row["id"], draft.handles))
            for handle in draft.handles:
                cited.setdefault(handle, line.place())

    # Each handle once and only cited ones: the citations above bound the number of rows.
    ids: dict[str, int] = {}
    for part in ("map", "questions"):
        if part not in parts:
            continue
        for line in _lines(folder, f"{part}/evidence.jsonl"):
            row = line.read(_EVIDENCE)
            if row["handle"] in ids:
                raise line.refuse("this handle is listed twice")
            if row["handle"] not in cited:
                raise line.refuse("nothing cites this evidence")
            confirmation = row["confirmation"]
            if confirmation is not None and confirmation["sha256"] == row["sha256"]:
                raise line.refuse("a confirmation names a revision other than the passage's own")
            ids[row["handle"]] = writer.evidence(row)
    for handle, line in cited.items():
        if handle not in ids:
            raise line.refuse("cites a passage no evidence line holds")

    for topic_id, (_, row) in topics.items():
        for position, c in enumerate(row["evidence"]):
            writer.cite_topic(topic_id, ids[c["handle"]], position, c["score"])
    for question_id, handles in links:
        for position, handle in enumerate(handles):
            writer.cite_question(question_id, ids[handle], position)

    for part, table in (("map", "topics"), ("questions", "questions")):
        if part in parts and (highest := _highest(folder, f"{part}/{table}.jsonl")):
            writer.highest_id(table, highest)
    return MapCounts(len(topics), len(links))


def _citation(row: Row, files: Mapping[tuple[str, str], str]) -> Citation | None:
    """None unless the passage is current at the listed revision."""
    listed = files.get((row["source"], row["relative_path"]))
    confirmation = row["confirmation"]
    if listed is None:
        return None
    if listed == row["sha256"]:
        stored = row
    elif confirmation is not None and listed == confirmation["sha256"]:
        stored = confirmation
    else:
        return None
    return Citation(
        stored["handle"], row["source"], row["relative_path"], listed, row["text"], stored["page"]
    )


class BankTransfer:
    def __init__(self, rows: TransferStore, bank: BankStore) -> None:
        self._rows = rows
        self._bank = bank

    async def dump(self, subject: str, folder: Path, parts: Sequence[str]) -> MapCounts:
        return await self._rows.dump(subject, lambda snapshot: _dump(snapshot, folder, parts))

    async def load(
        self,
        staged_home: Path,
        subject: str,
        folder: Path,
        parts: Sequence[str],
        files: Mapping[tuple[str, str], str],
        index: str | None,
    ) -> MapCounts:
        """Evidence records `index`, the one it arrived in. Evidence for a file that isn't in
        `files` is stored too, and reads as removed."""
        return await self._rows.at(staged_home).load(
            subject, lambda writer: _load(writer, folder, parts), index
        )

    async def citations(
        self, staged_home: Path, subject: str, files: Mapping[tuple[str, str], str]
    ) -> AsyncIterator[list[Citation]]:
        store = self._rows.at(staged_home)
        after = 0
        while rows := await store.evidence_after(subject, after, _BATCH):
            after = rows[-1][0]
            if found := [c for _, row in rows if (c := _citation(row, files))]:
                yield found

    async def question_count(self, subject: str) -> int:
        _, topics = await self._bank.overview(subject)
        return sum(t.question_count for t in topics)
