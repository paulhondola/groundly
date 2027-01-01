"""The map and the bank as data files, and back.

Each file holds one JSON object a line, rows in id order. `map/topics.jsonl` and
`questions/questions.jsonl` start with `{"highest_id": n}`, the highest id ever given; a subject
that never gave one writes an empty file. Loading reads a stranger's files: it runs the gates'
structural checks, never their searches, and one fault refuses everything. No message quotes text
from a line."""

import json
import secrets
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any, TypeVar

from groundly_contracts.rag import MAX_HEADING_PATH, Handle, Sha256, SourceName
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from pydantic_core import PydanticCustomError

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

_MAX_LINE = 4 * 2**20
_MAX_ID = 2**31 - 1
_MAX_TEXT, _MAX_SHORT = 100_000, 100


class UnexportableEvidence(ValueError):
    """Stored evidence that `load` would refuse; it names up to 10 of its files."""

    def __init__(self, paths: Sequence[str]) -> None:
        super().__init__(
            f"stored evidence holds a name, heading or passage import refuses, for {', '.join(paths[:10])}"
        )


class InvalidMapData(ValueError):
    def __init__(self, file: str, line: int, cause: str) -> None:
        super().__init__(f"{file}, line {line}: {cause}")


@dataclass(frozen=True)
class MapCounts:
    topics: int
    questions: int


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
            _Evidence.model_validate(row)
        except ValidationError:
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


def _relative_path(value: str) -> str:
    if "\\" in value or "\0" in value or any(s in ("", ".", "..") for s in value.split("/")):
        # its text reaches the refusal, so it never quotes the value
        raise PydanticCustomError("relative_path", "is not a relative path")
    return value


_T = TypeVar("_T")
_Id = Annotated[int, Field(ge=1, le=_MAX_ID)]
_Count = Annotated[int, Field(ge=0, le=_MAX_ID)]
_Short = Annotated[str, Field(min_length=1, max_length=_MAX_SHORT)]
# A line of 4 MiB holds a million wrong items: without `fail_fast` each becomes an error kept in
# memory, over 1 GB in all.
_List = Annotated[list[_T], Field(fail_fast=True)]


_UNKNOWN = "<unknown>"  # stands in for a line's unknown fields


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="before")
    @classmethod
    def _known_fields(cls, data: Any) -> Any:
        """All unknown fields become one: pydantic keeps an error for each in memory, and
        reports the known fields' faults first."""
        if isinstance(data, dict) and not data.keys() <= cls.model_fields.keys():
            return {k: v for k, v in data.items() if k in cls.model_fields} | {_UNKNOWN: None}
        return data


class _Header(_Strict):
    highest_id: _Count


class _TopicCitation(_Strict):
    handle: Handle
    score: float = Field(allow_inf_nan=False)


class _Topic(_Strict):
    id: _Id
    parent_id: _Id | None
    position: _Count
    title: str
    summary: str
    evidence: _List[_TopicCitation]


class _Option(_Strict):
    text: str
    correct: bool


class _Question(_Strict):
    id: _Id
    topic_id: _Id
    kind: str
    stem: str
    code: str | None
    reference_answer: str | None
    created_at: _Short
    options: _List[_Option]
    evidence: _List[Handle]


class _Confirmation(_Strict):
    sha256: Sha256
    page: _Id | None
    handle: str | None  # another computer's, or empty: never stored


class _Evidence(_Strict):
    handle: Handle
    source: SourceName
    relative_path: Annotated[str, AfterValidator(_relative_path)]
    sha256: Sha256
    page: _Id | None
    heading_path: Annotated[str, Field(max_length=MAX_HEADING_PATH)] | None
    text: str = Field(min_length=1, max_length=_MAX_TEXT)
    profile: _Short
    created_at: _Short
    confirmation: _Confirmation | None


_Shape = TypeVar("_Shape", bound=_Strict)


def _fault(error: ValidationError) -> str:
    """The first fault, by field and rule: never a value, nor a key that isn't Groundly's own."""
    first = error.errors(include_url=False, include_input=False, include_context=False)[0]
    if first["type"] == "json_invalid":
        return "not JSON Groundly can read"
    loc = first["loc"][:-1] if first["type"] == "extra_forbidden" else first["loc"]
    where = ".".join(map(str, loc))
    return f"{where}: {first['msg']}" if where else first["msg"]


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

    def read(self, shape: type[_Shape]) -> _Shape:
        if len(self.raw) > _MAX_LINE:
            raise self.refuse(f"the line is over {_MAX_LINE // 2**20} MiB")
        try:
            return shape.model_validate_json(self.raw)
        except ValidationError as e:
            raise self.refuse(_fault(e)) from None


def _lines(folder: Path, name: str) -> Iterator[_Line]:
    with (folder / name).open("rb") as data:
        number = 0
        while raw := data.readline(_MAX_LINE + 1):
            number += 1
            yield _Line(name, number, raw)


def _rows(folder: Path, name: str, shape: type[_Strict]) -> Iterator[tuple[_Line, dict[str, Any]]]:
    """The rows of a file that starts with the highest id ever given: each id once, none above
    it. An empty file has no rows."""
    lines = _lines(folder, name)
    first = next(lines, None)
    highest = 0 if first is None else first.read(_Header).highest_id
    seen: set[int] = set()
    for line in lines:
        row = line.read(shape).model_dump()
        if row["id"] in seen:
            raise line.refuse(f"id {row['id']} is used twice")
        if row["id"] > highest:
            raise line.refuse(f"id {row['id']} is above the highest id ever given, {highest}")
        seen.add(row["id"])
        yield line, row


def _highest(folder: Path, name: str) -> int:
    first = next(_lines(folder, name), None)
    return 0 if first is None else first.read(_Header).highest_id


def _read_topics(folder: Path) -> dict[int, tuple[_Line, dict[str, Any]]]:
    topics: dict[int, tuple[_Line, dict[str, Any]]] = {}
    for line, row in _rows(folder, "map/topics.jsonl", _Topic):
        if len(topics) >= MAX_TOPICS:
            raise line.refuse(f"the map has more than {MAX_TOPICS} topics")
        (draft,) = clean((TopicDraft(row["title"], row["summary"]),))
        if rejections := structural_rejections((draft,), (), None):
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
        for line, row in _rows(folder, "questions/questions.jsonl", _Question):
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
    # A bundle's handles only link its lines. Each row gets a fresh key, so none takes the place
    # of a passage this computer's index holds.
    ids: dict[str, int] = {}
    for part in ("map", "questions"):
        if part not in parts:
            continue
        for line in _lines(folder, f"{part}/evidence.jsonl"):
            row = line.read(_Evidence).model_dump()
            if row["handle"] in ids:
                raise line.refuse("this handle is listed twice")
            if row["handle"] not in cited:
                raise line.refuse("nothing cites this evidence")
            confirmation = row["confirmation"]
            if confirmation is not None and confirmation["sha256"] == row["sha256"]:
                raise line.refuse("a confirmation names a revision other than the passage's own")
            ids[row["handle"]] = writer.evidence(row | {"handle": secrets.token_hex(8)})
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
        index: str | None,
    ) -> MapCounts:
        """Evidence records `index`, the one it arrived in. Evidence for a file the bundle
        doesn't list is stored too, and reads as removed."""
        return await self._rows.at(staged_home).load(
            subject, lambda writer: _load(writer, folder, parts), index
        )

    async def counts(self, subject: str) -> MapCounts:
        _, topics = await self._bank.overview(subject)
        return MapCounts(
            sum(1 + len(t.subtopics) for t in topics), sum(t.question_count for t in topics)
        )
