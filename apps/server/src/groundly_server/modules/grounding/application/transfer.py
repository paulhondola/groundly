"""The map and the bank as data files, and back.

Each file holds one JSON object a line, rows in id order. `map/topics.jsonl` and
`questions/questions.jsonl` start with `{"highest_id": n}`, the highest id ever given; a subject
that never gave one writes an empty file. Loading reads a stranger's files: it runs the gates'
structural checks, never their searches, and one fault refuses everything. No message quotes text
from a line."""

import secrets
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

from groundly_contracts.rag import MAX_HEADING_PATH, Handle, Sha256, SourceName
from pydantic import AfterValidator, Field, ValidationError
from pydantic_core import PydanticCustomError

from groundly_server.infra.data_lines import (
    FailFastList,
    Line,
    LineFault,
    Strict,
    read_lines,
    write_lines,
)
from groundly_server.infra.data_lines import fault as _fault  # noqa: F401  # its tests read it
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

_MAX_ID = 2**31 - 1
_MAX_TEXT, _MAX_SHORT = 100_000, 100


class UnexportableEvidence(ValueError):
    """Stored evidence that `load` would refuse; it names up to 10 of its files."""

    def __init__(self, paths: Sequence[str]) -> None:
        super().__init__(
            f"stored evidence holds a name, heading or passage import refuses, for {', '.join(paths[:10])}"
        )


class InvalidMapData(LineFault):
    pass


@dataclass(frozen=True)
class MapCounts:
    topics: int
    questions: int
    # The highest ids ever given, which `dump` and `load` fill; no part of what is counted.
    highest_topic: int = field(default=0, compare=False)
    highest_question: int = field(default=0, compare=False)
    # Citations an export wrote with a mark, and those whose file its index failed to read.
    marked: int = field(default=0, compare=False)
    unread: int = field(default=0, compare=False)


def _importable(rows: Iterable[Row], refused: set[str]) -> Iterator[Row]:
    """The rows as they are, noting the files of those the reader's own check would refuse. Old
    evidence can cite a file no bundle lists, so the manifest's check never sees its name."""
    for row in rows:
        try:
            _Evidence.model_validate(row)
        except ValidationError:
            refused.add(f"{row['source']}/{row['relative_path']}")
        yield row


def _marked(
    rows: Iterable[Row],
    marks: Mapping[str, str] | None,
    lost: Mapping[str, str],
    unread: Collection[str],
    tally: Counter[str],
) -> Iterator[Row]:
    """Evidence lines with the marks they travel with; none without `marks`, which is a backup. A
    confirmation at the mark's revision would make the citation current again, so it stays here."""
    for row in rows:
        line = dict(row)
        stored = line.pop("not_found_at", None)
        key = line["handle"]
        # A stored mark alone came with an earlier bundle, whose export counted it.
        tally["marked"] += key in lost or (marks is not None and key in marks)
        tally["unread"] += key in unread
        if marks is not None and (mark := marks.get(key) or lost.get(key) or stored):
            line["not_found_at"] = mark
            if line["confirmation"] and line["confirmation"]["sha256"] == mark:
                line["confirmation"] = None
        yield line


def _dump(
    snapshot: TransferSnapshot | None,
    folder: Path,
    parts: Sequence[str],
    marks: Mapping[str, str] | None,
) -> MapCounts:
    counts = {"map": 0, "questions": 0}
    highests = {"map": 0, "questions": 0}
    refused: set[str] = set()
    exporting = snapshot is not None and marks is not None
    lost = snapshot.lost() if exporting else {}
    unread = snapshot.unread() if exporting else ()
    tally: Counter[str] = Counter()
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
            highest = highests[part] = snapshot.highest_id(table)
        header = {"highest_id": highest} if highest else None
        counts[part] = write_lines(folder, f"{part}/{rows_name}.jsonl", rows, header)
        lines = _importable(_marked(evidence, marks, lost, unread, tally), refused)
        write_lines(folder, f"{part}/evidence.jsonl", lines)
    if refused:
        raise UnexportableEvidence(sorted(refused))
    return MapCounts(
        counts["map"],
        counts["questions"],
        highests["map"],
        highests["questions"],
        tally["marked"],
        tally["unread"],
    )


def _relative_path(value: str) -> str:
    if "\\" in value or "\0" in value or any(s in ("", ".", "..") for s in value.split("/")):
        # its text reaches the refusal, so it never quotes the value
        raise PydanticCustomError("relative_path", "is not a relative path")
    return value


_Id = Annotated[int, Field(ge=1, le=_MAX_ID)]
_Count = Annotated[int, Field(ge=0, le=_MAX_ID)]
_Short = Annotated[str, Field(min_length=1, max_length=_MAX_SHORT)]


class _Header(Strict):
    highest_id: _Count


class _TopicCitation(Strict):
    handle: Handle
    score: float = Field(allow_inf_nan=False)


class _Topic(Strict):
    id: _Id
    parent_id: _Id | None
    position: _Count
    title: str
    summary: str
    evidence: FailFastList[_TopicCitation]


class _Option(Strict):
    text: str
    correct: bool


class _Question(Strict):
    id: _Id
    topic_id: _Id
    kind: str
    stem: str
    code: str | None
    reference_answer: str | None
    created_at: _Short
    options: FailFastList[_Option]
    evidence: FailFastList[Handle]


class _Confirmation(Strict):
    sha256: Sha256
    page: _Id | None
    handle: str | None  # another computer's, or empty: never stored


class _Evidence(Strict):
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
    not_found_at: Sha256 | None = None  # written only when there is one


def _rows(folder: Path, name: str, shape: type[Strict]) -> Iterator[tuple[Line, dict[str, Any]]]:
    """The rows of a file that starts with the highest id ever given: each id once, none above
    it. An empty file has no rows."""
    lines = read_lines(folder, name, InvalidMapData)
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
    first = next(read_lines(folder, name, InvalidMapData), None)
    return 0 if first is None else first.read(_Header).highest_id


def _read_topics(folder: Path) -> dict[int, tuple[Line, dict[str, Any]]]:
    topics: dict[int, tuple[Line, dict[str, Any]]] = {}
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
    cited: dict[str, Line] = {}  # handle -> the first line that cites it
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
        for line in read_lines(folder, f"{part}/evidence.jsonl", InvalidMapData):
            row = line.read(_Evidence).model_dump()
            if row["handle"] in ids:
                raise line.refuse("this handle is listed twice")
            if row["handle"] not in cited:
                raise line.refuse("nothing cites this evidence")
            confirmation = row["confirmation"]
            if confirmation is not None and confirmation["sha256"] == row["sha256"]:
                raise line.refuse("a confirmation names a revision other than the passage's own")
            if confirmation is not None and confirmation["sha256"] == row["not_found_at"]:
                raise line.refuse(
                    "a confirmation names the revision at which the text was not found"
                )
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

    highests = {"topics": 0, "questions": 0}
    for part, table in (("map", "topics"), ("questions", "questions")):
        if part in parts and (highest := _highest(folder, f"{part}/{table}.jsonl")):
            writer.highest_id(table, highest)
            highests[table] = highest
    return MapCounts(len(topics), len(links), highests["topics"], highests["questions"])


class BankTransfer:
    def __init__(self, rows: TransferStore, bank: BankStore) -> None:
        self._rows = rows
        self._bank = bank

    async def dump(
        self,
        subject: str,
        folder: Path,
        parts: Sequence[str],
        marks: Mapping[str, str] | None = None,
    ) -> MapCounts:
        """`marks`, from a citation's key to the revision at which its text wasn't found, makes an
        export, which also carries the stored marks; None is a backup, which carries none."""
        return await self._rows.dump(
            subject, lambda snapshot: _dump(snapshot, folder, parts, marks)
        )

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
