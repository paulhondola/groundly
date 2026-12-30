# `bundle-fixes` — Quicker export and import that say how far they are Implementation Plan

> **For agentic workers:** run this plan with `/deliver`. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Export and import are quicker, show how far they are, and name the real cause of a failure.

**Architecture:** The info request answers from the course's rows, so only the export itself prepares a bundle. Strict Pydantic models check each line of a bundle's map data. A working import keeps its progress on the live job in memory, never in `jobs.db`, and every job reply carries it.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, Pydantic, Mediary, SQLAlchemy Core, SQLite, httpx, Typer, pytest. No new dependency.

**Spec:** [Backup and sharing design](../specs/2026-12-26-v2-backup-and-sharing-design.md), the part marked `bundle-fixes`: Must items 1 to 7 and 47

**Card:** bundle-fixes, #119

**Rule files changed:** none

**Shared code:** none

**Lands after:** none

**Approved runs:** none

## Global Constraints

- Work from the repository root on this card's branch. "Item N" is a Must item of the spec.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. No task adds a dependency.
- Never open, read or write `~/.groundly`, and never stop a Groundly server or any process you did not start. Checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- No course material is needed. Every input is a fixture or generated.
- No database changes its version. `progress` is never stored.
- No bundle content goes into a log line, a span or a refusal, apart from a path or name that `quoted()` has cut.
- Not in this card: items 51 to 54. They go into the card's `later` issue when its PR opens.
- Edit neither the component's spec nor the architecture spec.
- **The diffs.** Each task gives its tests as one diff and its code as a second one. Each applies to the tree that the tasks before it leave. This prints diff `N` (1 is the tests, 2 the code) of task `T`:

  ```sh
  awk -v t=T -v n=N '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md
  ```

  Steps 1 and 3 of each task give the command filled in. If `main` moved and a hunk no longer fits, make that change by hand. The diffs were applied in order to `a0b2641e`, and the named tests passed on the result on macOS.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: when you edit by hand, change the body first and add the import last.
- Run the tests each task names, never the full suite.

## Decisions

- **The heading limit holds in every reader.** Evidence and passages both carry an imported heading path, so both refuse one over 1,000 characters. Export refuses such a heading too, because 9a's rule is that a subject exports only what import takes. The spec says that export refusals stay as in 9a; the owner approved this one addition to them.
- **`fail_fast` on every list of a line.** Without it, Pydantic keeps one error for each wrong item, and a 4 MiB line of wrong items took over 1 GB of memory.
- **`progress` is a field of the domain `Job`** that the table doesn't map, so the answer to a cancel carries it like the list and the detail do.
- **An import records 500 files at a time** and checks for a cancel before each batch.
- **A build or a citation lookup that breaks after a cancel was asked for** ends the job as cancelled, not failed.
- **A frozen RAG has no time limit in this card.** If neither the cancel nor the build ever returns, the job keeps waiting, as today. The owner decided this; [#182](https://github.com/paulhondola/groundly/issues/182) follows it up.
- **A long subject name is cut in every refusal of an import,** by one function in the `subjects` module (Task 2). Names of up to 80 characters read as before.

## Review Focus

1. A line's refusal never quotes a value or an unknown key: Pydantic's own messages can (Task 1).
2. The info request refuses a busy course and names import would refuse, and never waits for RAG (Task 3).
3. A cancel between the last batch and placing still places nothing (Task 4).
4. A stopping Core leaves the staging folder of an unfinished import for the next start, and never deletes it under a thread that is still writing (Task 4).
5. An import that ends while the list is being read shows no progress: the runner's progress is read before the rows (Task 5).

## Items and tasks

| Item | Tasks | Item | Tasks |
| --- | --- | --- | --- |
| 1 | 3, 7 | 5 | 4, 7 |
| 2 | 2, 7 | 6 | 5, 6, 7 |
| 3 | 1 | 7 | 2 (pipes), 4 (sentences, silent cancel) |
| 4 | 1 (heading), 2 (quoted path and name) | 47 | 3, 5, 6 |

No item needs Paul.

### Task 1: Check every line with a strict model

Items 3 and 4 (the heading limit).

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/rag.py`, `apps/server/src/groundly_server/modules/grounding/application/transfer.py`, `services/rag/src/groundly_rag/transfer.py`
- Test: `tests/server/test_bank_transfer.py`, `tests/rag/test_transfer.py`; run also `tests/security/test_bundle_import.py`, which holds 9a's hostile bundles

**Interfaces:**
- Consumes: `Handle`, `Sha256` and `SourceName` from `groundly_contracts.rag`.
- Produces: `groundly_contracts.rag.MAX_HEADING_PATH = 1000`. `BankTransfer`'s methods keep their signatures.

The models replace the hand-written checks. `_fault` builds the refusal from the field and Pydantic's rule only, and leaves an unknown key out, so nothing of the content is quoted.

- [x] **Step 1: Write the tests.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=1 -v n=1 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/tests/rag/test_transfer.py b/tests/rag/test_transfer.py
--- a/tests/rag/test_transfer.py
+++ b/tests/rag/test_transfer.py
@@ -238,6 +238,7 @@ async def test_an_export_leaves_index_db_unchanged(home):
         ("MAX_PASSAGES", 5, "more than 5 passages"),
         ("MAX_TEXT_CHARS", 10, "a passage too long"),
         ("MAX_LINE_BYTES", 100, "a passage too long"),
+        ("MAX_HEADING_PATH", 5, "a heading too long"),
     ],
 )
 async def test_an_export_a_build_would_refuse_is_refused(home, monkeypatch, limit, value, cause):
@@ -379,6 +380,7 @@ FAULTS = {
     "token count too large": ([_line(token_count=2**63)], None, "token_count"),
     "empty text": ([_line(text="")], None, "text"),
     "long text": ([_line(text="x" * 100_001)], None, "text"),
+    "long heading": ([_line(heading_path="x" * 1001)], None, "heading_path"),
     "lone surrogate": ([_line(text="\ud800")], None, "passage 1"),
     "short vectors": ([_line()], VECTOR[:-4], "vectors"),
     "fewer vectors": ([_line(), _line(position=1)], VECTOR, "vectors"),
diff --git a/tests/server/test_bank_transfer.py b/tests/server/test_bank_transfer.py
--- a/tests/server/test_bank_transfer.py
+++ b/tests/server/test_bank_transfer.py
@@ -24,7 +24,7 @@ from groundly_server.modules.grounding.adapters import (
     SqlQuestionStore,
     SqlTransferStore,
 )
-from groundly_server.modules.grounding.application import BankTransfer
+from groundly_server.modules.grounding.application import BankTransfer, transfer
 from groundly_server.modules.grounding.domain import (
     Checked,
     Option,
@@ -35,6 +35,7 @@ from groundly_server.modules.grounding.domain import (
 )
 from groundly_server.modules.subjects import Manifest
 from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
+from pydantic import ValidationError
 from sqlalchemy import update

 from tests.server.material_rows import change_material, confirm, insert_material
@@ -282,7 +283,7 @@ async def test_an_empty_map_loads_back(tmp_path, staged, has_database):
     assert await SqlMapStore(staged).read("os") == []


-@pytest.mark.parametrize("handle", [None, _handle(40), "junk", 7])
+@pytest.mark.parametrize("handle", [None, _handle(40), "junk"])
 async def test_a_confirmation_travels_without_a_handle(database, staged, tmp_path, handle):
     await _fill(database)
     with database.engine("os").begin() as conn:
@@ -425,16 +426,12 @@ def _confirmation(**changes):
     return _evidence_(confirmation={k: v for k, v in value.items() if v is not ...})


-# Valid JSON, so the case fails unless the parser really is made to give up on it.
-PARSER_GIVES_UP = b'"the parser gives up here"'
-
 FAULTS = {
     "not an object": _line("map/evidence", b"[1]"),
     "not json": _line("map/evidence", b"{secret"),
     "not utf-8": _line("map/evidence", b'{"a": "\xff"}'),
     "a blank line": _add("map/evidence", b""),
     "nested too deep": _line("map/evidence", b"[" * 100_000 + b"]" * 100_000),
-    "the parser gives up": _line("map/evidence", PARSER_GIVES_UP),
     "unknown key": _evidence_(secret_key=1),
     "missing key": _drop("map/evidence", "page"),
     "no header": lambda d: d["map/topics"].pop(0),
@@ -483,6 +480,7 @@ FAULTS = {
     "a bad sha256": _evidence_(sha256="secret"),
     "empty text": _evidence_(text=""),
     "long text": _evidence_(text="x" * 100_001),
+    "a long heading": _evidence_(heading_path="x" * 1001),
     "a bad handle": _evidence_(handle="secret"),
     "a page of 0": _evidence_(page=0),
     "a handle twice": _add("map/evidence", _evidence(1)),
@@ -503,18 +501,16 @@ FAULTS = {

 # What each refusal must say, so none passes for another's reason.
 CAUSES = {
-    "not an object": "must be a JSON object",
+    "not an object": "should be an object",
     "not json": "not JSON",
     "not utf-8": "not JSON",
     "a blank line": "not JSON",
-    # Whether this depth parses depends on the interpreter build and the thread's stack size.
-    "nested too deep": ("not JSON", "must be a JSON object"),
-    "the parser gives up": "not JSON",
-    "unknown key": "unknown key",
-    "missing key": "has no 'page'",
-    "no header": "unknown key",
-    "wrong type": "position: must be a whole number",
-    "a bool for a number": "id: must be a whole number",
+    "nested too deep": "not JSON",
+    "unknown key": "line 1: Extra inputs are not permitted",
+    "missing key": "page: Field required",
+    "no header": "highest_id: Field required",
+    "wrong type": "position: Input should be a valid integer",
+    "a bool for a number": "id: Input should be a valid integer",
     "a line over 4 MiB": "over 4 MiB",
     "151 topics": "more than 150 topics",
     "a third level": "cannot have subtopics",
@@ -523,7 +519,7 @@ CAUSES = {
     "its own parent": "cannot have subtopics",
     "a long title": "the title is 201",
     "a long summary": "the summary is 501",
-    "a lone surrogate": "title: is not valid UTF-8",
+    "a lone surrogate": "not JSON",
     "a topic with no evidence": "a topic cites 1 to 5",
     "a topic with six": "a topic cites 1 to 5",
     "a topic citing one twice": "a topic cites 1 to 5",
@@ -541,27 +537,28 @@ CAUSES = {
     "a question on no topic": "topic 8 is not a topic without subtopics",
     "201 questions": "the most it can",
     "two same stems": "already has this question",
-    "an invalid source": "not a valid source name",
+    "an invalid source": "source: String should match",
     "a path with dots": "not a relative path",
     "an absolute path": "not a relative path",
     "a path with a backslash": "not a relative path",
-    "a bad sha256": "sha256: must be 64",
-    "empty text": "text: must be 1 to",
-    "long text": "text: must be 1 to",
-    "a bad handle": "handle: must be 16",
-    "a page of 0": "page: must be a whole number",
+    "a bad sha256": "sha256: String should match",
+    "empty text": "text: String should have at least 1",
+    "long text": "text: String should have at most 100000",
+    "a long heading": "heading_path: String should have at most 1000 characters",
+    "a bad handle": "handle: String should match",
+    "a page of 0": "page: Input should be greater than or equal to 1",
     "a handle twice": "listed twice",
     "a handle in both files": "listed twice",
     "evidence nothing cites": "nothing cites",
     "a cited handle without evidence": "no evidence line holds",
-    "a confirmation without a handle": "has no 'handle'",
+    "a confirmation without a handle": "confirmation.handle: Field required",
     "a confirmation of the same revision": "other than the passage's own",
     "a topic id twice": "id 1 is used twice",
     "a question id twice": "id 1 is used twice",
-    "an id below 1": "id: must be a whole number",
-    "an id too large": "id: must be a whole number",
-    "a highest id below 0": "highest_id: must be",
-    "a highest id too large": "highest_id: must be",
+    "an id below 1": "id: Input should be greater than or equal to 1",
+    "an id too large": "id: Input should be less than or equal to 2147483647",
+    "a highest id below 0": "highest_id: Input should be greater",
+    "a highest id too large": "highest_id: Input should be less",
     "a highest id below a topic": "above the highest id",
     "a highest id below a question": "above the highest id",
 }
@@ -577,30 +574,94 @@ async def test_the_hand_built_data_is_sound(staged, tmp_path):


 @pytest.mark.parametrize("fault", FAULTS)
-async def test_a_fault_refuses_the_whole_load(staged, tmp_path, monkeypatch, fault):
+async def test_a_fault_refuses_the_whole_load(staged, tmp_path, fault):
     data = _good()
     FAULTS[fault](data)
     _write(tmp_path / "data", data)
-    parse = json.loads
-
-    def loads(text, *args, **kwargs):
-        if text.strip() == PARSER_GIVES_UP.decode():
-            raise RecursionError
-        return parse(text, *args, **kwargs)
-
-    monkeypatch.setattr(json, "loads", loads)
     with pytest.raises(InvalidMapData) as refused:
         await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")
     message = str(refused.value)
     assert ".jsonl, line " in message
-    causes = CAUSES[fault]
-    assert any(c in message for c in ([causes] if isinstance(causes, str) else causes))
+    assert CAUSES[fault] in message
     assert "secret" not in message.lower()
     with sqlite3.connect(staged._path("os")) as conn:
         for table in ("topics", "questions", "evidence"):
             assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


+# Where one object of each kind stands in the sound data: file, line index, and the way inside it.
+KINDS = {
+    "the map's header": ("map/topics", 0, ()),
+    "a topic": ("map/topics", 1, ()),
+    "a topic's citation": ("map/topics", 1, ("evidence", 0)),
+    "the bank's header": ("questions/questions", 0, ()),
+    "a question": ("questions/questions", 1, ()),
+    "an option": ("questions/questions", 1, ("options", 0)),
+    "evidence": ("map/evidence", 0, ()),
+    "a confirmation": ("map/evidence", 0, ("confirmation",)),
+}
+
+
+@pytest.mark.parametrize("fault", ["missing", "unknown", "wrong type"])
+@pytest.mark.parametrize("kind", KINDS)
+async def test_every_field_of_every_kind_of_line_is_checked(staged, tmp_path, kind, fault):
+    name, index, way = KINDS[kind]
+
+    def spoiled(field):
+        data = _good()
+        _confirmation()(data)
+        found = data[name][index]
+        for step in way:
+            found = found[step]
+        if fault == "missing":
+            del found[field]
+        else:
+            found[field] = {"secret": 1}
+        return data
+
+    data = _good()
+    _confirmation()(data)
+    row = data[name][index]
+    for step in way:
+        row = row[step]
+    fields = ["secret_field"] if fault == "unknown" else list(row)
+    for field in fields:
+        _write(tmp_path / "data", spoiled(field))
+        with pytest.raises(InvalidMapData) as refused:
+            await _transfer(staged).load(
+                tmp_path / "staged", "os", tmp_path / "data", BOTH, "default"
+            )
+        message = str(refused.value)
+        assert message.startswith(f"{name}.jsonl, line {index + 1}: "), message
+        assert "secret" not in message.lower()
+        assert fault == "unknown" or field in message
+
+
+async def test_a_heading_of_1000_characters_loads(staged, tmp_path):
+    data = _good()
+    _evidence_(heading_path="x" * 1000)(data)
+    _write(tmp_path / "data", data)
+    loaded = await _transfer(staged).load(
+        tmp_path / "staged", "os", tmp_path / "data", BOTH, "default"
+    )
+    assert loaded == MapCounts(1, 1)
+
+
+@pytest.mark.parametrize(
+    ("shape", "field"),
+    [
+        (transfer._Topic, "evidence"),
+        (transfer._Question, "options"),
+        (transfer._Question, "evidence"),
+    ],
+)
+def test_a_list_of_wrong_items_stops_at_the_first(shape, field):
+    """Every error is kept in memory: a million of them take over 1 GB."""
+    with pytest.raises(ValidationError) as refused:
+        shape.model_validate_json(json.dumps({field: [1] * 1000}))
+    assert len([e for e in refused.value.errors() if e["loc"][0] == field]) == 1
+
+
 async def test_the_refusal_names_the_file_and_line(staged, tmp_path):
     data = _good()
     _add("map/topics", _topic_line(2, title="x" * 201))(data)
@@ -674,14 +735,19 @@ async def test_the_question_count_counts_every_topic(database):
     assert await _transfer(database).question_count("os") == 3


-async def test_evidence_a_load_would_refuse_is_not_dumped(database, tmp_path):
+@pytest.mark.parametrize(
+    ("change", "named"),
+    [
+        ({"relative_path": "old\\b.pdf"}, r"course/old\\b\.pdf"),
+        ({"heading_path": "x" * 1001}, r"heading .* course/b\.pdf"),
+    ],
+)
+async def test_evidence_a_load_would_refuse_is_not_dumped(database, tmp_path, change, named):
     """Old evidence can cite a file no bundle lists, so only this check sees its name."""
     await _fill(database)
     with database.engine("os").begin() as conn:
         conn.execute(
-            update(evidence_table)
-            .where(evidence_table.c.relative_path == "b.pdf")
-            .values(relative_path="old\\b.pdf")
+            update(evidence_table).where(evidence_table.c.relative_path == "b.pdf").values(**change)
         )
-    with pytest.raises(UnexportableEvidence, match=r"course/old\\b\.pdf"):
+    with pytest.raises(UnexportableEvidence, match=named):
         await _transfer(database).dump("os", tmp_path / "data", BOTH)
```

- [x] **Step 2: Watch them fail.**

```sh
uv run --locked pytest -q --continue-on-collection-errors tests/server/test_bank_transfer.py tests/rag/test_transfer.py
```

Expected: `test_bank_transfer.py` fails at its import of what doesn't exist yet, and two tests of `test_transfer.py` fail for the heading and its constant.

- [x] **Step 3: Write the code.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=1 -v n=2 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/apps/server/src/groundly_server/modules/grounding/application/transfer.py b/apps/server/src/groundly_server/modules/grounding/application/transfer.py
--- a/apps/server/src/groundly_server/modules/grounding/application/transfer.py
+++ b/apps/server/src/groundly_server/modules/grounding/application/transfer.py
@@ -7,15 +7,15 @@ structural checks, never their searches, and one fault refuses everything. No me
 from a line."""

 import json
-import math
-import re
 import secrets
-from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
+from collections.abc import Iterable, Iterator, Sequence
 from dataclasses import dataclass, replace
 from pathlib import Path
-from typing import Any
+from typing import Annotated, Any, TypeVar

-from groundly_contracts.rag import HANDLE_PATTERN
+from groundly_contracts.rag import MAX_HEADING_PATH, Handle, Sha256, SourceName
+from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError
+from pydantic_core import PydanticCustomError

 from groundly_server.modules.grounding.domain import (
     MAX_SOURCES,
@@ -36,13 +36,10 @@ from groundly_server.modules.grounding.ports import (
     TransferStore,
     TransferWriter,
 )
-from groundly_server.modules.subjects import InvalidSourceName, SourceName

 _MAX_LINE = 4 * 2**20
 _MAX_ID = 2**31 - 1
 _MAX_TEXT, _MAX_SHORT = 100_000, 100
-_HANDLE = re.compile(HANDLE_PATTERN)
-_SHA256 = re.compile(r"[0-9a-f]{64}")


 class UnexportableEvidence(ValueError):
@@ -50,7 +47,7 @@ class UnexportableEvidence(ValueError):

     def __init__(self, paths: Sequence[str]) -> None:
         super().__init__(
-            f"stored evidence holds a name or passage import refuses, for {', '.join(paths[:10])}"
+            f"stored evidence holds a name, heading or passage import refuses, for {', '.join(paths[:10])}"
         )


@@ -89,8 +86,8 @@ def _importable(rows: Iterable[Row], refused: set[str]) -> Iterator[Row]:
     evidence can cite a file no bundle lists, so the manifest's check never sees its name."""
     for row in rows:
         try:
-            _EVIDENCE(row)
-        except ValueError:
+            _Evidence.model_validate(row)
+        except ValidationError:
             refused.add(f"{row['source']}/{row['relative_path']}")
         yield row

@@ -118,153 +115,91 @@ def _dump(snapshot: TransferSnapshot | None, folder: Path, parts: Sequence[str])
     return MapCounts(counts["map"], counts["questions"])


-# A check takes a value from a line and gives it back as stored, or raises ValueError.
-Check = Callable[[Any], Any]
+def _relative_path(value: str) -> str:
+    if "\\" in value or "\0" in value or any(s in ("", ".", "..") for s in value.split("/")):
+        # its text reaches the refusal, so it never quotes the value
+        raise PydanticCustomError("relative_path", "is not a relative path")
+    return value


-def _int(low: int = 0, high: int = _MAX_ID) -> Check:
-    def check(value: Any) -> int:
-        # bool compares equal to integers, so the type itself is checked
-        if type(value) is not int or not low <= value <= high:
-            raise ValueError(f"must be a whole number from {low} to {high}")
-        return value
+_T = TypeVar("_T")
+_Id = Annotated[int, Field(ge=1, le=_MAX_ID)]
+_Count = Annotated[int, Field(ge=0, le=_MAX_ID)]
+_Short = Annotated[str, Field(min_length=1, max_length=_MAX_SHORT)]
+# A line of 4 MiB holds a million wrong items: without `fail_fast` each becomes an error kept in
+# memory, over 1 GB in all.
+_List = Annotated[list[_T], Field(fail_fast=True)]

-    return check

+class _Strict(BaseModel):
+    model_config = ConfigDict(extra="forbid", strict=True)

-def _str(value: Any) -> str:
-    if not isinstance(value, str):
-        raise ValueError("must be text")  # noqa: TRY004 - one refusal type
-    try:
-        value.encode()
-    except UnicodeEncodeError:
-        raise ValueError("is not valid UTF-8") from None
-    return value

+class _Header(_Strict):
+    highest_id: _Count

-def _sized(limit: int) -> Check:
-    def check(value: Any) -> str:
-        if not 0 < len(_str(value)) <= limit:
-            raise ValueError(f"must be 1 to {limit} characters")
-        return value

-    return check
+class _TopicCitation(_Strict):
+    handle: Handle
+    score: float = Field(allow_inf_nan=False)


-def _matching(pattern: re.Pattern[str], what: str) -> Check:
-    def check(value: Any) -> str:
-        if not pattern.fullmatch(_str(value)):
-            raise ValueError(f"must be {what}")
-        return value
+class _Topic(_Strict):
+    id: _Id
+    parent_id: _Id | None
+    position: _Count
+    title: str
+    summary: str
+    evidence: _List[_TopicCitation]

-    return check

+class _Option(_Strict):
+    text: str
+    correct: bool

-def _optional(inner: Check) -> Check:
-    return lambda value: None if value is None else inner(value)

+class _Question(_Strict):
+    id: _Id
+    topic_id: _Id
+    kind: str
+    stem: str
+    code: str | None
+    reference_answer: str | None
+    created_at: _Short
+    options: _List[_Option]
+    evidence: _List[Handle]

-def _list(inner: Check) -> Check:
-    def check(value: Any) -> list[Any]:
-        if not isinstance(value, list):
-            raise ValueError("must be a list")  # noqa: TRY004 - one refusal type
-        return [inner(item) for item in value]

-    return check
+class _Confirmation(_Strict):
+    sha256: Sha256
+    page: _Id | None
+    handle: str | None  # another computer's, or empty: never stored


-def _bool(value: Any) -> bool:
-    if type(value) is not bool:
-        raise ValueError("must be true or false")
-    return value
+class _Evidence(_Strict):
+    handle: Handle
+    source: SourceName
+    relative_path: Annotated[str, AfterValidator(_relative_path)]
+    sha256: Sha256
+    page: _Id | None
+    heading_path: Annotated[str, Field(max_length=MAX_HEADING_PATH)] | None
+    text: str = Field(min_length=1, max_length=_MAX_TEXT)
+    profile: _Short
+    created_at: _Short
+    confirmation: _Confirmation | None


-def _score(value: Any) -> float:
-    try:
-        finite = type(value) in (int, float) and math.isfinite(value)
-    except OverflowError:  # an integer no float holds
-        finite = False
-    if not finite:
-        raise ValueError("must be a finite number")
-    return float(value)
-
-
-def _source(value: Any) -> str:
-    try:
-        return SourceName.parse(_str(value))
-    except InvalidSourceName:
-        raise ValueError("is not a valid source name") from None
-
-
-def _relative_path(value: Any) -> str:
-    path = _str(value)
-    if "\\" in path or "\0" in path or any(s in ("", ".", "..") for s in path.split("/")):
-        raise ValueError("is not a relative path")
-    return path
-
-
-def _object(fields: Mapping[str, Check]) -> Check:
-    def check(value: Any) -> dict[str, Any]:
-        if not isinstance(value, dict):
-            raise ValueError("must be a JSON object")  # noqa: TRY004 - one refusal type
-        if not value.keys() <= fields.keys():
-            raise ValueError("has an unknown key")
-        found = {}
-        for name, inner in fields.items():
-            if name not in value:
-                raise ValueError(f"has no {name!r}")
-            try:
-                found[name] = inner(value[name])
-            except ValueError as e:
-                raise ValueError(f"{name}: {e}") from None
-        return found
-
-    return check
-
-
-_sha256 = _matching(_SHA256, "64 lowercase hex characters")
-_handle = _matching(_HANDLE, "16 lowercase hex characters")
-_HEADER = _object({"highest_id": _int()})
-_TOPIC = _object(
-    {
-        "id": _int(1),
-        "parent_id": _optional(_int(1)),
-        "position": _int(),
-        "title": _str,
-        "summary": _str,
-        "evidence": _list(_object({"handle": _handle, "score": _score})),
-    }
-)
-_QUESTION = _object(
-    {
-        "id": _int(1),
-        "topic_id": _int(1),
-        "kind": _str,
-        "stem": _str,
-        "code": _optional(_str),
-        "reference_answer": _optional(_str),
-        "created_at": _sized(_MAX_SHORT),
-        "options": _list(_object({"text": _str, "correct": _bool})),
-        "evidence": _list(_handle),
-    }
-)
-_EVIDENCE = _object(
-    {
-        "handle": _handle,
-        "source": _source,
-        "relative_path": _relative_path,
-        "sha256": _sha256,
-        "page": _optional(_int(1)),
-        "heading_path": _optional(_str),
-        "text": _sized(_MAX_TEXT),
-        "profile": _sized(_MAX_SHORT),
-        "created_at": _sized(_MAX_SHORT),
-        # The `handle` of a confirmation is another computer's, or empty: any value, ignored.
-        "confirmation": _optional(
-            _object({"sha256": _sha256, "page": _optional(_int(1)), "handle": lambda _: None})
-        ),
-    }
-)
+_Shape = TypeVar("_Shape", bound=_Strict)
+
+
+def _fault(error: ValidationError) -> str:
+    """The first fault, by field and rule: never a value, nor a key that isn't Groundly's own."""
+    first = error.errors(include_url=False, include_input=False, include_context=False)[0]
+    if first["type"] == "json_invalid":
+        return "not JSON Groundly can read"
+    loc = first["loc"][:-1] if first["type"] == "extra_forbidden" else first["loc"]
+    where = ".".join(map(str, loc))
+    return f"{where}: {first['msg']}" if where else first["msg"]


 @dataclass(frozen=True)
@@ -282,17 +217,13 @@ class _Line:
     def refuse(self, cause: str) -> InvalidMapData:
         return InvalidMapData(self.file, self.number, cause)

-    def read(self, shape: Check) -> Any:
+    def read(self, shape: type[_Shape]) -> _Shape:
         if len(self.raw) > _MAX_LINE:
             raise self.refuse(f"the line is over {_MAX_LINE // 2**20} MiB")
         try:
-            value = json.loads(self.raw.decode("utf-8"))
-        except (ValueError, RecursionError):
-            raise self.refuse("not JSON Groundly can read") from None
-        try:
-            return shape(value)
-        except ValueError as e:
-            raise self.refuse(str(e)) from None
+            return shape.model_validate_json(self.raw)
+        except ValidationError as e:
+            raise self.refuse(_fault(e)) from None


 def _lines(folder: Path, name: str) -> Iterator[_Line]:
@@ -303,15 +234,15 @@ def _lines(folder: Path, name: str) -> Iterator[_Line]:
             yield _Line(name, number, raw)


-def _rows(folder: Path, name: str, shape: Check) -> Iterator[tuple[_Line, dict[str, Any]]]:
+def _rows(folder: Path, name: str, shape: type[_Strict]) -> Iterator[tuple[_Line, dict[str, Any]]]:
     """The rows of a file that starts with the highest id ever given: each id once, none above
     it. An empty file has no rows."""
     lines = _lines(folder, name)
     first = next(lines, None)
-    highest = 0 if first is None else first.read(_HEADER)["highest_id"]
+    highest = 0 if first is None else first.read(_Header).highest_id
     seen: set[int] = set()
     for line in lines:
-        row = line.read(shape)
+        row = line.read(shape).model_dump()
         if row["id"] in seen:
             raise line.refuse(f"id {row['id']} is used twice")
         if row["id"] > highest:
@@ -322,12 +253,12 @@ def _rows(folder: Path, name: str, shape: Check) -> Iterator[tuple[_Line, dict[s

 def _highest(folder: Path, name: str) -> int:
     first = next(_lines(folder, name), None)
-    return 0 if first is None else first.read(_HEADER)["highest_id"]
+    return 0 if first is None else first.read(_Header).highest_id


 def _read_topics(folder: Path) -> dict[int, tuple[_Line, dict[str, Any]]]:
     topics: dict[int, tuple[_Line, dict[str, Any]]] = {}
-    for line, row in _rows(folder, "map/topics.jsonl", _TOPIC):
+    for line, row in _rows(folder, "map/topics.jsonl", _Topic):
         if len(topics) >= MAX_TOPICS:
             raise line.refuse(f"the map has more than {MAX_TOPICS} topics")
         (draft,) = clean((TopicDraft(row["title"], row["summary"]),))
@@ -363,7 +294,7 @@ def _load(writer: TransferWriter, folder: Path, parts: Sequence[str]) -> MapCoun
     if "questions" in parts:
         parents = {row["parent_id"] for _, row in topics.values()}
         stems: dict[int, set[str]] = {}
-        for line, row in _rows(folder, "questions/questions.jsonl", _QUESTION):
+        for line, row in _rows(folder, "questions/questions.jsonl", _Question):
             topic = row["topic_id"]
             if topic not in topics or topic in parents:
                 raise line.refuse(f"topic {topic} is not a topic without subtopics")
@@ -407,7 +338,7 @@ def _load(writer: TransferWriter, folder: Path, parts: Sequence[str]) -> MapCoun
         if part not in parts:
             continue
         for line in _lines(folder, f"{part}/evidence.jsonl"):
-            row = line.read(_EVIDENCE)
+            row = line.read(_Evidence).model_dump()
             if row["handle"] in ids:
                 raise line.refuse("this handle is listed twice")
             if row["handle"] not in cited:
diff --git a/packages/contracts/src/groundly_contracts/rag.py b/packages/contracts/src/groundly_contracts/rag.py
--- a/packages/contracts/src/groundly_contracts/rag.py
+++ b/packages/contracts/src/groundly_contracts/rag.py
@@ -11,6 +11,8 @@ Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
 # Names one indexed passage of one revision; public as the id a question cites.
 HANDLE_PATTERN: str = r"^[0-9a-f]{16}$"
 Handle = Annotated[str, Field(pattern=HANDLE_PATTERN)]
+# The longest heading path a bundle carries, in characters.
+MAX_HEADING_PATH = 1000


 def _relative(value: str) -> str:
diff --git a/services/rag/src/groundly_rag/transfer.py b/services/rag/src/groundly_rag/transfer.py
--- a/services/rag/src/groundly_rag/transfer.py
+++ b/services/rag/src/groundly_rag/transfer.py
@@ -14,6 +14,7 @@ from pathlib import Path
 from typing import Annotated

 from groundly_contracts.rag import (
+    MAX_HEADING_PATH,
     RagBuiltFile,
     RagFile,
     RagIndexedFile,
@@ -71,7 +72,7 @@ class _Line(_Strict):
     sha256: str
     position: _Count
     page: _Page | None
-    heading_path: str | None
+    heading_path: Annotated[str, Field(max_length=MAX_HEADING_PATH)] | None
     text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
     ranking_text: str
     source_spans: list[_Span]
@@ -199,6 +200,8 @@ def _write(conn: sqlite3.Connection, index: Path, files: list[RagIndexedFile]) -
                         f"the index holds more than {MAX_PASSAGES} passages, the most a bundle "
                         "carries"
                     )
+                if heading is not None and len(heading) > MAX_HEADING_PATH:
+                    raise TransferRefused("the index holds a heading too long for a bundle")
                 encoded = json.dumps(
                     line,
                     sort_keys=True,
```

- [x] **Step 4: Run the tests and the checks.** The test lines don't depend on each other and may run at the same time.

```sh
uv run --locked pytest -q tests/server/test_bank_transfer.py tests/rag/test_transfer.py tests/security/test_bundle_import.py
uv run --locked --all-packages ruff check src apps packages services tests
uv run --locked ruff format --check apps/server/src/groundly_server/modules/grounding/application/transfer.py packages/contracts/src/groundly_contracts/rag.py services/rag/src/groundly_rag/transfer.py tests/rag/test_transfer.py tests/server/test_bank_transfer.py
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages lint-imports --no-cache
```

Expected: all pass.

- [x] **Step 5: Commit.** Stage the files named above.

```sh
git commit -m "fix: check each line of a bundle with a strict model"
```

### Task 2: Store course files as they are, cut every quoted path and name, refuse named pipes

Items 2, 4 (the quoted path) and 7 (named pipes), and the spec's rule that every refusal shortens a path or a name from the bundle.

**Files:**
- Modify: `apps/server/src/groundly_server/modules/sharing/adapters.py`, `apps/server/src/groundly_server/modules/sharing/domain.py`, `apps/server/src/groundly_server/modules/subjects/{domain,__init__}.py`, `apps/server/src/groundly_server/modules/jobs/application.py`, `apps/server/src/groundly_server/infra/rag.py`
- Test: `tests/server/bundles.py`, `tests/server/test_bundle_reader.py`, `tests/server/test_bundle_format.py`, `tests/server/test_export.py`, `tests/server/test_import.py`, `tests/server/test_job_runner.py`, `tests/contracts/test_http_rag.py`, `tests/integration/test_core_process.py`; run also `tests/integration/test_import_http.py`

**Interfaces:**
- Produces, in `tests/server/bundles.py`: the mark `needs_pipes` and the context manager `named_pipe(path)`, which yields an event that is set when something waited on the pipe.
- Produces, in the `subjects` package: `short_name(name: str) -> str`, which keeps a name of up to 80 characters and cuts a longer one to its first 80 and `...`.
- `adapters._copy` keeps its name and arguments: `tests/integration/test_core_process.py` replaces it.

`sound_bundle` writes every entry compressed, as 9a did, so `test_a_bundle_of_9a_imports_with_its_confirmations` in `test_import_http.py` is the check that a 9a bundle still imports. A stored file is copied so fast that the test of a client that leaves needs a Core that pauses in the copy; the diff adds one.

A bundle's own subject name can have 255 characters. These refusals of an import, or of its retry, repeat it, and now cut it with `short_name`: `SubjectExists`, `SubjectBusy`, `SubjectNotFound`, `LeftoverSubjectData` and `SourcesFileInvalid` (in their path), `ReplacedSubjectSetAside`, `ReplaceRetryRefused`, and what RAG answers to a refused build. `ReplaceRetryRefused` is cut where it is raised, because a domain imports no other module. A name of up to 80 characters keeps today's message and command exactly. A command that shows a cut name can't be copied, but no name holds a dot, so it is refused and never replaces another subject. `sound_bundle` cuts its file name, because a file name has at most 255 characters too.

- [x] **Step 1: Write the tests.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=2 -v n=1 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/tests/contracts/test_http_rag.py b/tests/contracts/test_http_rag.py
--- a/tests/contracts/test_http_rag.py
+++ b/tests/contracts/test_http_rag.py
@@ -1063,6 +1063,14 @@ async def test_a_transfer_sends_its_request_and_validates_the_reply(
         await getattr(refused, call)(request_)


+async def test_a_refused_build_cuts_a_long_subject_name():
+    name = "a" * 255
+    rag, _ = _replying(409, {"detail": f"subject {name} is busy (importing)"})
+    with pytest.raises(RagFailed) as refused:
+        await rag.build_index(_BUILD.model_copy(update={"subject": name}))
+    assert str(refused.value) == f"subject {'a' * 80}... is busy (importing)"
+
+
 @pytest.mark.parametrize(
     ("call", "request_", "body"),
     [
diff --git a/tests/integration/test_core_process.py b/tests/integration/test_core_process.py
--- a/tests/integration/test_core_process.py
+++ b/tests/integration/test_core_process.py
@@ -759,10 +759,20 @@ def test_a_start_clears_transfers_and_restores_a_subject_and_a_copy_moved_aside(
         core.wait(20)


+# An export that takes a second over each file, so that its folder is seen.
+PAUSING_EXPORT = """
+import time
+from groundly_server.modules.sharing import adapters
+copy = adapters._copy
+adapters._copy = lambda *args: time.sleep(1) or copy(*args)
+from groundly_server.__main__ import main
+main()
+"""
+
+
 def test_a_client_gone_before_the_first_byte_leaves_no_staging_folder(tmp_path, monkeypatch):
     home = tmp_path / "home"
-    # Long enough to compress for the folder to be seen.
-    _seed_course(tmp_path, home, os.urandom(32 * 1024 * 1024))
+    _seed_course(tmp_path, home, b"a lecture")
     port = _free_port()
     env = {
         **os.environ,
@@ -771,7 +781,7 @@ def test_a_client_gone_before_the_first_byte_leaves_no_staging_folder(tmp_path,
         "GROUNDLY_RAG_EMBEDDER": "hash",
     }
     monkeypatch.setenv("GROUNDLY_HOME", str(home))
-    core = subprocess.Popen([sys.executable, "-m", "groundly_server"], env=env)
+    core = subprocess.Popen([sys.executable, "-c", PAUSING_EXPORT], env=env)
     try:
         _until(runtime.read_start, "start.json")
         with socket.create_connection(("127.0.0.1", port)) as connection:
diff --git a/tests/server/bundles.py b/tests/server/bundles.py
--- a/tests/server/bundles.py
+++ b/tests/server/bundles.py
@@ -1,14 +1,17 @@
 """Hand-built bundles for tests: a zip written entry by entry, and one small consistent bundle."""

+import contextlib
 import dataclasses
 import hashlib
 import json
 import os
+import threading
 import zipfile
-from collections.abc import Callable
+from collections.abc import Callable, Iterator
 from pathlib import Path

 import numpy as np
+import pytest
 from groundly_rag.embedder import HashEmbedder
 from groundly_rag.index_store import passage_handle
 from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION
@@ -164,7 +167,29 @@ def sound_bundle(tmp_path: Path, **changes) -> Path:
     content = {name: data[name] for name in entries}
     if "materials" in manifest.parts:
         content[f"materials/{SOURCE}/{PATH}"] = FILE
-    return write_bundle(tmp_path / f"{manifest.subject}.groundly", manifest, content)
+    return write_bundle(tmp_path / f"{manifest.subject[:80]}.groundly", manifest, content)
+
+
+needs_pipes = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes in folders")
+
+
+@contextlib.contextmanager
+def named_pipe(path: Path) -> Iterator[threading.Event]:
+    """A named pipe at `path`, which nobody writes to: whoever opens it to read waits. After 5 s
+    such a wait is ended, and the event is set, so that a test fails instead of hanging."""
+    waited = threading.Event()
+    os.mkfifo(path)
+
+    def end_the_wait() -> None:
+        waited.set()
+        os.close(os.open(path, os.O_RDWR))
+
+    timer = threading.Timer(5, end_the_wait)
+    timer.start()
+    try:
+        yield waited
+    finally:
+        timer.cancel()


 class CaseTellingRegistry(FileRegistry):
diff --git a/tests/server/test_bundle_format.py b/tests/server/test_bundle_format.py
--- a/tests/server/test_bundle_format.py
+++ b/tests/server/test_bundle_format.py
@@ -399,6 +399,32 @@ def test_a_long_value_is_cut_and_the_cause_stays(change, cause):
     assert cause in message and len(message) < 600, message[:600]


+WIDE = "/".join(["n" * 249] * 20)  # 4,999 characters, and allowed
+DEEP = "\U000e0001" * 4_935 + "/x" * 64  # a character `repr` writes as ten
+
+
+@pytest.mark.parametrize(
+    "paths",
+    [
+        ("n" * 5_000,),
+        (DEEP,),
+        (WIDE + "\\",),
+        ("." + WIDE,),
+        ("dist/" + WIDE,),
+        (WIDE, WIDE),
+        (WIDE, WIDE.upper()),
+        (WIDE, WIDE + "/x"),
+    ],
+    ids=["segment", "deep", "backslash", "hidden", "ignored", "twice", "case", "file and folder"],
+)
+def test_a_refusal_over_a_path_of_5000_characters_stays_under_500(paths):
+    files = tuple(sharing.BundleFile("slides", path, SHA, 1, None) for path in paths)
+    raw = sharing.manifest_bytes(dataclasses.replace(manifest(), files=files))
+    with pytest.raises(sharing.InvalidBundle) as refused:
+        sharing.read_manifest(raw)
+    assert len(str(refused.value)) < 500
+
+
 @pytest.mark.parametrize("name", ["../x", "", ".", "a/b", "é", "-a", "a" * 65, "x" * 300, 3, None])
 def test_a_malformed_index_name_is_refused(name):
     raw = sharing.manifest_bytes(dataclasses.replace(manifest(), representation=name))
diff --git a/tests/server/test_bundle_reader.py b/tests/server/test_bundle_reader.py
--- a/tests/server/test_bundle_reader.py
+++ b/tests/server/test_bundle_reader.py
@@ -1,6 +1,7 @@
 """Reading a bundle from a stranger: every zip fault is refused before a byte is written, and an
 entry is never read past what the manifest declares."""

+import dataclasses
 import hashlib
 import shutil
 import stat
@@ -18,6 +19,7 @@ from groundly_server.modules.sharing import (
     MAX_MANIFEST_BYTES,
     PARTS,
     SPARE_BYTES,
+    BundleFile,
     BundleNotFound,
     InvalidBundle,
     adapters,
@@ -26,7 +28,16 @@ from groundly_server.modules.sharing import (
 )
 from groundly_server.modules.sharing.adapters import ZipBundles

-from tests.server.bundles import FILE, PATH, SOURCE, sound_bundle, write_bundle
+from tests.server.bundles import (
+    FILE,
+    PATH,
+    SHA,
+    SOURCE,
+    named_pipe,
+    needs_pipes,
+    sound_bundle,
+    write_bundle,
+)

 PASSAGES = "index/passages.jsonl"
 ENTRIES = [name for part in PARTS for name in DATA_ENTRIES.get(part, ())]
@@ -194,6 +205,14 @@ def test_the_path_must_be_an_absolute_path_of_a_file(tmp_path):
         ZipBundles().manifest(tmp_path / "a\0b")


+@needs_pipes
+def test_a_named_pipe_in_place_of_a_bundle_is_refused(tmp_path):
+    path = tmp_path / "apd.groundly"
+    with named_pipe(path) as waited, pytest.raises(InvalidBundle, match="not a file"):
+        ZipBundles().manifest(path)
+    assert not waited.is_set()
+
+
 _End = namedtuple("_End", "entries size offset")


@@ -274,6 +293,19 @@ def test_a_wrong_digest_is_refused(tmp_path):
     assert not (tmp_path / "out/data" / PASSAGES).exists()


+def test_a_long_path_with_a_wrong_digest_is_cut(tmp_path):
+    long = "/".join(["n" * 200] * 3)
+    manifest = ZipBundles().manifest(sound_bundle(tmp_path))
+    manifest = dataclasses.replace(manifest, files=(BundleFile(SOURCE, long, SHA, len(FILE), 3),))
+    data = _content(tmp_path / "apd.groundly")
+    del data[f"materials/{SOURCE}/{PATH}"]
+    data[f"materials/{SOURCE}/{long}"] = FILE[:-1] + b"!"
+    path = write_bundle(tmp_path / "long.groundly", manifest, data)
+    with pytest.raises(InvalidBundle, match="has the wrong size or digest") as refused:
+        _extract(path, tmp_path)
+    assert len(str(refused.value)) < 500
+
+
 def test_a_groundly_1_bundle_is_refused_by_name(tmp_path):
     path = tmp_path / "old.groundly"
     with zipfile.ZipFile(path, "w") as bundle:
diff --git a/tests/server/test_export.py b/tests/server/test_export.py
--- a/tests/server/test_export.py
+++ b/tests/server/test_export.py
@@ -41,7 +41,7 @@ from groundly_server.modules.subjects import (
 )
 from groundly_server.modules.subjects.adapters import FileRegistry

-from tests.server.bundles import FILE, PATH, SHA, SOURCE, sound_bundle
+from tests.server.bundles import FILE, PATH, SHA, SOURCE, named_pipe, needs_pipes, sound_bundle


 def _material(path: str, content: bytes, **over) -> Material:
@@ -371,6 +371,29 @@ async def test_a_missing_file_an_unplugged_source_and_a_changed_file_refuse_mate
     assert course.staging() == []


+@needs_pipes
+async def test_a_named_pipe_in_place_of_a_course_file_refuses_materials(tmp_path):
+    course = _Course(tmp_path)
+    path = course.folder / "b.pdf"
+    path.unlink()
+    with (
+        named_pipe(path) as waited,
+        pytest.raises(MaterialsUnavailable, match=r"missing: course/b\.pdf"),
+    ):
+        await _export(course)
+    assert not waited.is_set() and course.staging() == []
+
+
+async def test_course_files_are_stored_and_data_files_compressed(tmp_path):
+    course = _Course(tmp_path, "a.pdf", "scan.png", "notes.md")
+    exported = await _export(course)
+    with zipfile.ZipFile(exported.path) as bundle:
+        kinds = {i.filename: i.compress_type for i in bundle.infolist()}
+    stored = {name for name, kind in kinds.items() if kind == zipfile.ZIP_STORED}
+    assert stored == {f"materials/course/{name}" for name in ("a.pdf", "scan.png", "notes.md")}
+    assert {kinds[name] for name in kinds.keys() - stored} == {zipfile.ZIP_DEFLATED}
+
+
 async def test_each_file_that_cannot_be_copied_is_listed_under_its_own_cause(tmp_path):
     course = _Course(tmp_path)
     _missing(course)
diff --git a/tests/server/test_import.py b/tests/server/test_import.py
--- a/tests/server/test_import.py
+++ b/tests/server/test_import.py
@@ -50,10 +50,12 @@ from groundly_server.modules.subjects import (
     InvalidSubjectName,
     LeftoverSubjectData,
     Manifest,
+    ReplacedSubjectSetAside,
     Source,
     SourcesFileInvalid,
     SubjectBusy,
     SubjectExists,
+    SubjectNotFound,
 )
 from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
 from groundly_server.modules.subjects.application import SubjectCatalog
@@ -351,6 +353,84 @@ async def test_a_damaged_manifest_name_is_refused_and_replaced_under_the_subject
     assert rig.registry.manifest("apd").name == "apd"


+LONG_NAME = "a" * 255  # the longest a bundle's subject can have
+
+
+@pytest.mark.parametrize("existing", [LONG_NAME, LONG_NAME.upper()], ids=["same", "other case"])
+async def test_a_long_name_that_is_taken_is_cut_in_the_refusal(tmp_path, existing):
+    rig = _Rig(tmp_path)
+    rig.registry = CaseTellingRegistry(rig.home)
+    rig.catalog = SubjectCatalog(rig.registry, rig.store)
+    rig.make_subject(existing)
+    path = sound_bundle(tmp_path, subject=LONG_NAME)
+    for attempt in (_enqueue(rig, path), _run(rig, path, LONG_NAME)):
+        with pytest.raises(SubjectExists, match="already exists") as refused:
+            await attempt
+        assert existing not in str(refused.value) and len(str(refused.value)) < 500
+
+
+@pytest.mark.parametrize(
+    ("refusal", "short"),
+    [
+        (
+            lambda name: SubjectExists(name),
+            (
+                "apd already exists — import it under another name with `--as`, or replace it with "
+                "`--replace`"
+            ),
+        ),
+        (
+            lambda name: SubjectExists(name, name.upper()),
+            (
+                "apd already exists, and APD differs from it only in case — pass `--as apd "
+                "--replace` to replace it, or another name with `--as`"
+            ),
+        ),
+        (
+            lambda name: SubjectBusy(name, 7, "running"),
+            "apd has job 7 running — wait for it or run `groundly jobs cancel 7`",
+        ),
+        (
+            lambda name: SubjectNotFound(name),
+            "no subject named apd — index it first: groundly index apd <folder>",
+        ),
+        (
+            lambda name: LeftoverSubjectData(Path("subjects") / name),
+            (
+                f"{Path('subjects/apd')} holds data from an earlier development build of Groundly — "
+                "remove that folder first"
+            ),
+        ),
+        (
+            lambda name: SourcesFileInvalid(Path("subjects") / name / "m.json", "manifest", "bad"),
+            f"{Path('subjects/apd/m.json')}: manifest: bad",
+        ),
+        (
+            lambda name: ReplacedSubjectSetAside(name, OSError(errno.EACCES, "denied")),
+            (
+                "apd is set aside: it could not be put back (EACCES) — run `groundly stop`, then "
+                "`groundly start` to bring it back, before you import or index apd again"
+            ),
+        ),
+    ],
+    ids=[
+        "exists",
+        "other case",
+        "busy",
+        "not found",
+        "leftover",
+        "unreadable",
+        "set aside",
+    ],
+)
+def test_a_refusal_cuts_a_long_name_and_leaves_a_short_one(refusal, short):
+    assert str(refusal("apd")) == short
+    for name in ("a" * 80, "a-Z_9" * 16):
+        assert name in str(refusal(name))
+    message = str(refusal(LONG_NAME))
+    assert "a" * 80 + "..." in message and "a" * 81 not in message and len(message) < 500
+
+
 async def test_the_job_checks_the_name_again(tmp_path):
     rig = _Rig(tmp_path)
     path = sound_bundle(tmp_path)
diff --git a/tests/server/test_job_runner.py b/tests/server/test_job_runner.py
--- a/tests/server/test_job_runner.py
+++ b/tests/server/test_job_runner.py
@@ -886,6 +886,25 @@ async def test_an_import_retry_refusal_never_names_a_damaged_manifest_name(tmp_p
     await runner.shutdown()


+async def test_an_import_retry_refusal_cuts_a_long_name(tmp_path):
+    from groundly_server.modules.jobs.application import RetryJobHandler
+
+    async def broken(_cancel):
+        raise JobFailed("no")
+
+    name = "a" * 255
+    registry = FileRegistry(tmp_path / "home")
+    runner, store, _ = await make(importer=ScriptedImporter(broken))
+    handler = RetryJobHandler(runner, store, SubjectCatalog(registry, InMemorySubjectStore()))
+    job = await runner.enqueue_import(name, "/b", True)
+    await finished(store, job.id)
+    registry.write_manifest(Manifest(name, None, "t"))
+    with pytest.raises(ReplaceRetryRefused, match=r"--as a{80}\.\.\. --replace`$") as refused:
+        await handler.handle(RetryJob(job.id))
+    assert "a" * 81 not in str(refused.value)
+    await runner.shutdown()
+
+
 async def test_an_import_retry_for_a_busy_subject_is_refused_as_busy(tmp_path):
     from groundly_server.modules.jobs.application import RetryJobHandler

```

- [x] **Step 2: Watch them fail.**

```sh
uv run --locked pytest -q --continue-on-collection-errors tests/server/test_bundle_reader.py tests/server/test_bundle_format.py tests/server/test_export.py tests/server/test_import.py tests/server/test_job_runner.py tests/contracts/test_http_rag.py
```

Expected: 14 failed: `test_a_long_path_with_a_wrong_digest_is_cut`, `test_a_refusal_over_a_path_of_5000_characters_stays_under_500[deep]`, `test_course_files_are_stored_and_data_files_compressed`, both cases of `test_a_long_name_that_is_taken_is_cut_in_the_refusal`, all 7 of `test_a_refusal_cuts_a_long_name_and_leaves_a_short_one`, `test_an_import_retry_refusal_cuts_a_long_name` and `test_a_refused_build_cuts_a_long_subject_name`.

The two named-pipe tests pass at once, because today's code already refuses a pipe. To see each fail, remove the check for a regular file that it guards, in the bundle's opening and in `_copy`, run it, and restore the check.

- [x] **Step 3: Write the code.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=2 -v n=2 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/apps/server/src/groundly_server/infra/rag.py b/apps/server/src/groundly_server/infra/rag.py
--- a/apps/server/src/groundly_server/infra/rag.py
+++ b/apps/server/src/groundly_server/infra/rag.py
@@ -73,7 +73,7 @@ from groundly_server.infra.workers import (
     UnknownProfile,
     WorkerBusy,
 )
-from groundly_server.modules.subjects import SubjectBeingIndexed
+from groundly_server.modules.subjects import SubjectBeingIndexed, short_name
 from groundly_server.modules.system import WorkerState
 from groundly_server.settings import Settings

@@ -427,7 +427,8 @@ class HttpRag:
             f"importing {request.subject}", "/transfer/build", request, timeout=None
         )
         if response.status_code != 200:
-            raise self._fail(response)
+            cause = str(self._fail(response))  # may name the subject, as a bundle spelled it
+            raise RagFailed(cause.replace(request.subject, short_name(request.subject)))
         result = _reply(RagTransferBuild, response)
         built = [(f.source, f.relative_path) for f in result.files]
         if not result.cancelled and built != [(f.source, f.relative_path) for f in request.files]:
diff --git a/apps/server/src/groundly_server/modules/jobs/application.py b/apps/server/src/groundly_server/modules/jobs/application.py
--- a/apps/server/src/groundly_server/modules/jobs/application.py
+++ b/apps/server/src/groundly_server/modules/jobs/application.py
@@ -73,6 +73,7 @@ from groundly_server.modules.subjects import (
     SubjectName,
     SubjectNotFound,
     own_spelling,
+    short_name,
 )

 log = logging.getLogger(__name__)
@@ -992,7 +993,7 @@ class RetryJobHandler:
                 assert manifest is not None  # it exists
                 name = own_spelling(job.subject, manifest.name)
                 if (job.params or {}).get("replace"):
-                    raise ReplaceRetryRefused(cmd.job_id, name)
+                    raise ReplaceRetryRefused(cmd.job_id, short_name(name))
                 raise SubjectExists(name, job.subject)
             return await self._runner.retry(cmd.job_id)

diff --git a/apps/server/src/groundly_server/modules/sharing/adapters.py b/apps/server/src/groundly_server/modules/sharing/adapters.py
--- a/apps/server/src/groundly_server/modules/sharing/adapters.py
+++ b/apps/server/src/groundly_server/modules/sharing/adapters.py
@@ -198,7 +198,7 @@ def _save(
                 digest.update(chunk)
                 out.write(chunk)
         if (read, digest.hexdigest()) != (size, expected):
-            raise InvalidBundle(f"entry {info.orig_filename!r} has the wrong size or digest")
+            raise InvalidBundle(f"entry {quoted(info.orig_filename)} has the wrong size or digest")
         saved = True
     finally:
         if not saved:
@@ -218,7 +218,10 @@ def _copy(bundle: zipfile.ZipFile, file: BundleFile, root: Path | None) -> str |
     except OSError:
         return "cannot be read"
     digest, size = hashlib.sha256(), 0
-    with source, bundle.open(material_entry(file), "w", force_zip64=True) as entry:
+    # Stored as it is: course files are mostly PDFs and images, compressed already.
+    info = zipfile.ZipInfo(material_entry(file))
+    info.compress_type = zipfile.ZIP_STORED
+    with source, bundle.open(info, "w", force_zip64=True) as entry:
         while True:
             try:
                 # One byte past the listed size is enough to know a file grew.
diff --git a/apps/server/src/groundly_server/modules/sharing/domain.py b/apps/server/src/groundly_server/modules/sharing/domain.py
--- a/apps/server/src/groundly_server/modules/sharing/domain.py
+++ b/apps/server/src/groundly_server/modules/sharing/domain.py
@@ -224,7 +224,7 @@ def _relative_path(value: Any) -> str:
     # Counted before the split: a hostile path holds millions of segments.
     if (depth := path.count("/") + 1) > _MAX_SEGMENTS:
         raise InvalidBundle(
-            f"a path of {depth} segments, over {_MAX_SEGMENTS}: it starts {path[:80]!r}"
+            f"a path of {depth} segments, over {_MAX_SEGMENTS}: it starts {quoted(path[:80])}"
         )
     if "\\" in path or "\0" in path:
         raise InvalidBundle(f"{quoted(path)} holds a backslash or a NUL")
diff --git a/apps/server/src/groundly_server/modules/subjects/__init__.py b/apps/server/src/groundly_server/modules/subjects/__init__.py
--- a/apps/server/src/groundly_server/modules/subjects/__init__.py
+++ b/apps/server/src/groundly_server/modules/subjects/__init__.py
@@ -52,6 +52,7 @@ from groundly_server.modules.subjects.domain import (
     coverage,
     index_kept,
     own_spelling,
+    short_name,
     unread_cause,
 )
 from groundly_server.modules.subjects.ports import MaterialUnreadable
@@ -109,5 +110,6 @@ __all__ = [
     "coverage",
     "index_kept",
     "own_spelling",
+    "short_name",
     "unread_cause",
 ]
diff --git a/apps/server/src/groundly_server/modules/subjects/domain.py b/apps/server/src/groundly_server/modules/subjects/domain.py
--- a/apps/server/src/groundly_server/modules/subjects/domain.py
+++ b/apps/server/src/groundly_server/modules/subjects/domain.py
@@ -18,6 +18,18 @@ _NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


 UNREADABLE = "This course's data can't be read"
+_MAX_SHOWN = 80
+
+
+def short_name(name: str) -> str:
+    """A subject's name as a refusal shows it: a bundle can bring one of 255 characters. No name
+    holds a dot, so a command copied with a cut one is refused and never meets another subject."""
+    return name if len(name) <= _MAX_SHOWN else f"{name[:_MAX_SHOWN]}..."
+
+
+def _short_path(path: Path) -> Path:
+    """`path` with each long part cut, as one can be a subject's name."""
+    return Path(*map(short_name, path.parts))


 class InvalidSubjectName(ValueError):
@@ -27,6 +39,7 @@ class InvalidSubjectName(ValueError):

 class SubjectNotFound(LookupError):
     def __init__(self, name: str) -> None:
+        name = short_name(name)
         super().__init__(
             f"no subject named {name} — index it first: groundly index {name} <folder>"
         )
@@ -47,20 +60,23 @@ class SubjectBeingIndexed(RuntimeError):
 class SubjectBusy(RuntimeError):
     def __init__(self, subject: str, job_id: int, state: str) -> None:
         super().__init__(
-            f"{subject} has job {job_id} {state} — wait for it or run `groundly jobs cancel {job_id}`"
+            f"{short_name(subject)} has job {job_id} {state} — wait for it or run "
+            f"`groundly jobs cancel {job_id}`"
         )


 class SubjectExists(RuntimeError):
     def __init__(self, subject: str, asked: str | None = None) -> None:
-        if asked is None or asked == subject:
+        same = asked is None or asked == subject
+        subject = short_name(subject)
+        if same:
             super().__init__(
                 f"{subject} already exists — import it under another name with `--as`, "
                 "or replace it with `--replace`"
             )
         else:
             super().__init__(
-                f"{subject} already exists, and {asked} differs from it only in case — pass "
+                f"{subject} already exists, and {short_name(asked)} differs from it only in case — pass "
                 f"`--as {subject} --replace` to replace it, or another name with `--as`"
             )

@@ -300,6 +316,7 @@ class ReplacedSubjectSetAside(OSError):
     """A replace failed and could not put the old subject back: the next start does."""

     def __init__(self, subject: str, error: OSError) -> None:
+        subject = short_name(subject)
         super().__init__(_set_aside(subject, subject, error))


@@ -313,14 +330,14 @@ class ReplacedCopySetAside(OSError):
 class LeftoverSubjectData(RuntimeError):
     def __init__(self, folder: Path) -> None:
         super().__init__(
-            f"{folder} holds data from an earlier development build of Groundly — "
+            f"{_short_path(folder)} holds data from an earlier development build of Groundly — "
             "remove that folder first"
         )


 class SourcesFileInvalid(ValueError):
     def __init__(self, path: Path, entry: str, fault: str) -> None:
-        super().__init__(f"{path}: {entry}: {fault}")
+        super().__init__(f"{_short_path(path)}: {entry}: {fault}")
         self.path, self.entry, self.fault = path, entry, fault


```

- [x] **Step 4: Run the tests and the checks.** The test lines don't depend on each other and may run at the same time.

```sh
uv run --locked pytest -q tests/server/test_bundle_reader.py tests/server/test_bundle_format.py tests/server/test_export.py tests/server/test_import.py tests/server/test_job_runner.py tests/contracts/test_http_rag.py tests/security/test_bundle_import.py
uv run --locked pytest -q tests/integration/test_core_process.py -k 'export or client_gone'
uv run --locked pytest -q tests/integration/test_import_http.py -k '9a or round_trip'
uv run --locked --all-packages ruff check src apps packages services tests
uv run --locked ruff format --check apps/server/src/groundly_server/infra/rag.py apps/server/src/groundly_server/modules/jobs/application.py apps/server/src/groundly_server/modules/sharing/adapters.py apps/server/src/groundly_server/modules/sharing/domain.py apps/server/src/groundly_server/modules/subjects/__init__.py apps/server/src/groundly_server/modules/subjects/domain.py tests/contracts/test_http_rag.py tests/integration/test_core_process.py tests/server/bundles.py tests/server/test_bundle_format.py tests/server/test_bundle_reader.py tests/server/test_export.py tests/server/test_import.py tests/server/test_job_runner.py
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages lint-imports --no-cache
```

Expected: all pass.

- [x] **Step 5: Commit.** Stage the files named above.

```sh
git commit -m "fix: store course files uncompressed and cut every quoted path and name"
```

### Task 3: Answer the info request from the rows

Items 1 and 47 (the info route).

**Files:**
- Modify: `apps/server/src/groundly_server/modules/sharing/{application,domain,ports}.py`, `apps/server/src/groundly_server/modules/grounding/application/transfer.py`, `apps/server/src/groundly_server/hosts/api.py`, `packages/contracts/src/groundly_contracts/api.py`, `apps/cli/src/groundly_cli/app.py`, `docs/v2/parity.md`
- Regenerate: `apps/ui/openapi.json`, `apps/ui/src/lib/api/schema.d.ts`
- Test: `tests/server/test_export.py`, `tests/server/test_import.py`, `tests/server/test_bank_transfer.py`, `tests/integration/test_export_http.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Produces: `MapData.counts(subject: str) -> MapCounts`, which replaces `question_count`; `GetExportInfoHandler(subjects, map_data, admissions)`, without the RAG port; `ExportPart.size: int | None` in the domain and in the DTO, null for every part but `materials`.
- `ExportBundleHandler` keeps its arguments and gathers once.

`_course` is what the info request and the export share: under the admission, it refuses an unknown or busy course and file names that import refuses. An index that lost a file is found by the export only. In `test_import.py` the rig's attribute `counts` becomes `held`, because `counts` is now a method of the port.

- [x] **Step 1: Write the tests.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=3 -v n=1 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/tests/cli/test_cli.py b/tests/cli/test_cli.py
--- a/tests/cli/test_cli.py
+++ b/tests/cli/test_cli.py
@@ -1603,7 +1603,10 @@ class FakeExporter:
         return ExportInfo(
             file_name=f"{subject}.groundly",
             subject=subject,
-            parts=[ExportPart(name="materials", size=2_500_000, count=12)],
+            parts=[
+                ExportPart(name="materials", size=2_500_000, count=12),
+                ExportPart(name="index", size=None, count=340),
+            ],
             sentence=f"this bundle contains only the files indexed in {subject}",
             waiting=self.counts[0],
             failed=self.counts[1],
@@ -1629,6 +1632,7 @@ def test_export_prints_what_the_bundle_holds_and_writes_it_here(exporter):
     assert r.exit_code == 0, r.output
     assert "this bundle contains only the files indexed in apd" in r.output
     assert re.search(r"materials\s+2\.5 MB\s+12 files", r.output)
+    assert re.search(r"index\s+340 passages", r.output)
     assert exporter.calls == [("apd", Path("apd.groundly"), "materials", False)]


diff --git a/tests/integration/test_export_http.py b/tests/integration/test_export_http.py
--- a/tests/integration/test_export_http.py
+++ b/tests/integration/test_export_http.py
@@ -9,6 +9,7 @@ import sqlite3
 import zipfile

 import pytest
+from groundly_server.infra.rag import HttpRag
 from groundly_server.modules.sharing import DATA_ENTRIES, PARTS, read_manifest
 from groundly_telemetry import setup_tracing, shutdown_tracing

@@ -41,9 +42,29 @@ async def test_an_export_is_a_zip_of_the_expected_entries(core, tmp_path):
         assert list(entries) == ["bundle.json", *DATA, *materials] and materials
         assert manifest.questions == len(ids) and manifest.topics and manifest.passages
         assert _staged(tmp_path) == []
-        info = (await client.get(f"{ROUTE}/info")).json()
-        assert [p["name"] for p in info["parts"]] == list(PARTS)
+
+
+async def test_info_counts_what_the_bundle_holds_without_asking_rag(core, tmp_path, monkeypatch):
+    async with _course(core, tmp_path) as (_mcp, client, *_):
+        manifest = read_manifest((await _export(client))["bundle.json"])
+
+        async def refused(*_args):
+            raise AssertionError("info asked RAG")
+
+        monkeypatch.setattr(HttpRag, "export_passages", refused)
+        r = await client.get(f"{ROUTE}/info")
+        assert r.status_code == 200, r.text
+        info = r.json()
         assert info["file_name"] == "demo.groundly" and _staged(tmp_path) == []
+        assert {p["name"]: p["count"] for p in info["parts"]} == {
+            "materials": len(manifest.files),
+            "index": manifest.passages,
+            "map": manifest.topics,
+            "questions": manifest.questions,
+        }
+        assert [p["size"] for p in info["parts"]] == [sum(f.size for f in manifest.files)] + [
+            None
+        ] * 3


 async def test_a_second_export_has_the_same_data_entries(core, tmp_path):
diff --git a/tests/server/test_bank_transfer.py b/tests/server/test_bank_transfer.py
--- a/tests/server/test_bank_transfer.py
+++ b/tests/server/test_bank_transfer.py
@@ -315,7 +315,7 @@ async def test_a_part_is_written_and_read_only_when_named(database, staged, tmp_
         tmp_path / "staged", "os", tmp_path / "data", ("map",), "default"
     )
     assert loaded == MapCounts(4, 0)
-    assert await _transfer(staged).question_count("os") == 0
+    assert await _transfer(staged).counts("os") == MapCounts(4, 0)


 def _evidence(n, **changes):
@@ -723,16 +723,18 @@ async def test_evidence_for_an_unlisted_file_loads_and_reads_as_removed(database
     assert [s.state for s in topic.sources] == ["current", "removed"]


-async def test_the_question_count_of_a_subject_without_a_bank_is_zero(tmp_path):
+async def test_a_subject_without_a_bank_counts_nothing(tmp_path):
     FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
     database = SubjectDatabase(tmp_path)
-    assert await _transfer(database).question_count("os") == 0
+    assert await _transfer(database).counts("os") == MapCounts(0, 0)
     assert not database.exists("os")


-async def test_the_question_count_counts_every_topic(database):
+async def test_the_counts_are_those_of_a_dump(database, tmp_path):
     await _fill(database)
-    assert await _transfer(database).question_count("os") == 3
+    counts = await _transfer(database).counts("os")
+    assert counts == await _transfer(database).dump("os", tmp_path / "data", BOTH)
+    assert counts.topics and counts.questions == 3


 @pytest.mark.parametrize(
diff --git a/tests/server/test_export.py b/tests/server/test_export.py
--- a/tests/server/test_export.py
+++ b/tests/server/test_export.py
@@ -108,6 +108,9 @@ class _Course:
         return folder

     # MapData
+    async def counts(self, subject: str) -> MapCounts:
+        return MapCounts(2, 1)
+
     async def dump(self, subject: str, folder: Path, parts) -> MapCounts:
         self.dumped.append(tuple(parts))
         if self.unexportable:
@@ -186,7 +189,7 @@ async def test_a_damaged_manifest_name_reaches_no_path_of_the_export(tmp_path, d


 async def _info(course: _Course, parts: str | None = None):
-    handler = GetExportInfoHandler(course, course, course, course)
+    handler = GetExportInfoHandler(course, course, course)
     return await handler.handle(GetExportInfo("apd", parts))


@@ -204,7 +207,7 @@ async def test_a_bundle_lists_only_searchable_files(tmp_path):
     course.add("replaced.pdf", status=None, changed=True)
     summary = await _info(course)
     assert (summary.waiting, summary.failed) == (2, 1)
-    course.asked.clear()
+    assert [p.count for p in summary.parts[:2]] == [1, 1]
     exported = await _export(course)
     entries = _entries(exported.path)
     manifest = read_manifest(entries["bundle.json"])
@@ -473,8 +476,9 @@ async def test_the_manifest_matches_the_entries(tmp_path):
     assert course.staging() == []


-async def test_info_reports_sizes_and_counts_and_leaves_nothing_behind(tmp_path):
+async def test_info_answers_from_the_rows_alone(tmp_path):
     course = _Course(tmp_path)
+    course.stale = ["b.pdf"]  # only preparing the bundle finds it
     summary = await _info(course)
     assert (summary.file_name, summary.subject) == ("apd.groundly", "apd")
     assert summary.sentence.startswith("this bundle contains everything indexed in apd")
@@ -484,9 +488,41 @@ async def test_info_reports_sizes_and_counts_and_leaves_nothing_behind(tmp_path)
         ("map", 2),
         ("questions", 1),
     ]
-    assert summary.parts[0].size == sum(m.size for m in course.rows)
-    assert summary.parts[1].size == len(b"{}\n") + 8
-    assert course.staging() == []
+    assert [p.size for p in summary.parts] == [sum(m.size for m in course.rows), None, None, None]
+    assert course.asked == [] and course.dumped == []
+    assert not (course.home / "transfers").exists()
+
+
+async def test_info_counts_no_map_it_was_not_asked_for(tmp_path):
+    course = _Course(tmp_path)
+
+    async def unread(_subject):
+        raise AssertionError("the map was read")
+
+    course.counts = unread  # pyrefly: ignore
+    assert [p.name for p in (await _info(course, "materials,index")).parts] == [
+        "materials",
+        "index",
+    ]
+
+
+async def test_info_and_an_export_prepare_the_bundle_once(tmp_path):
+    course = _Course(tmp_path)
+    await _info(course)
+    await _export(course)
+    assert len(course.asked) == len(course.dumped) == 1
+
+
+async def test_info_refuses_what_the_rows_already_show(tmp_path):
+    course = _Course(tmp_path, "x.pdf")
+    course.job = ("apd", 7, "running")
+    with pytest.raises(SubjectBusy, match="7"):
+        await _info(course)
+    course.job = None
+    course.rows = [_material("a\\b.pdf", b"x")]
+    with pytest.raises(NotExportable):
+        await _info(course)
+    assert course.asked == [] and course.dumped == []


 async def test_the_sound_bundle_is_sound(tmp_path):
diff --git a/tests/server/test_import.py b/tests/server/test_import.py
--- a/tests/server/test_import.py
+++ b/tests/server/test_import.py
@@ -87,7 +87,7 @@ class _Rig:
         self.lock = asyncio.Lock()
         self.job: tuple[str, int, str] | None = None
         self.enqueued: list[tuple] = []
-        self.counts = MapCounts(2, 1)
+        self.held = MapCounts(2, 1)
         self.existing_questions = 0
         # what the lookup asks about, and whether the built index holds a text there
         self.cited_files = [LookupFile(SOURCE, PATH, SHA, "t")]
@@ -140,7 +140,7 @@ class _Rig:
     async def load(self, staged_home, subject, folder, parts, index):
         self._step("load")
         self.loaded = (subject, tuple(parts))
-        return self.counts
+        return self.held

     # CitationCheck: the real lookup over a store that wants one current citation of each file
     async def check_import(self, staged_home, subject, index, check):
@@ -154,8 +154,8 @@ class _Rig:
             for c in request.citations
         ]

-    async def question_count(self, subject):
-        return self.existing_questions
+    async def counts(self, subject):
+        return MapCounts(0, self.existing_questions)

     # Passages
     async def build_index(self, request):
@@ -516,9 +516,9 @@ async def test_the_admission_is_held_for_the_recheck_and_for_placing_only(tmp_pa
 async def test_counts_that_differ_from_the_manifest_refuse_the_import(tmp_path, count):
     rig = _Rig(tmp_path)
     if count == "topics":
-        rig.counts = MapCounts(1, 1)
+        rig.held = MapCounts(1, 1)
     elif count == "questions":
-        rig.counts = MapCounts(2, 0)
+        rig.held = MapCounts(2, 0)
     else:
         rig.chunks = 2
     with pytest.raises(InvalidBundle, match=count):
@@ -676,7 +676,7 @@ async def test_the_items_are_the_file_list(tmp_path):
 async def test_the_material_rows_are_the_file_list(tmp_path, materials):
     rig = _Rig(tmp_path)
     parts = ("materials", "index") if materials else ("index",)
-    rig.counts = MapCounts(0, 0)
+    rig.held = MapCounts(0, 0)
     await _run(rig, sound_bundle(tmp_path, parts=parts))
     (row,) = await rig.store.materials("apd", "default")
     assert (row.source, row.relative_path, row.sha256, row.size) == (SOURCE, PATH, SHA, len(FILE))
@@ -938,7 +938,7 @@ async def test_materials_without_an_index_record_none(tmp_path):

 async def test_an_empty_map_and_no_file_record_none(tmp_path):
     rig = _Rig(tmp_path)
-    rig.counts, rig.cited_files = MapCounts(0, 0), []
+    rig.held, rig.cited_files = MapCounts(0, 0), []
     path = sound_bundle(
         tmp_path, parts=("index", "map"), files=(), passages=0, topics=0, questions=0
     )
```

- [x] **Step 2: Watch them fail.**

```sh
uv run --locked pytest -q --continue-on-collection-errors tests/server/test_export.py tests/server/test_import.py tests/server/test_bank_transfer.py tests/integration/test_export_http.py
```

Expected: 12 failed: the handler still takes four arguments, `counts` doesn't exist, and the HTTP test finds that info asked RAG.

- [x] **Step 3: Write the code.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=3 -v n=2 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/apps/cli/src/groundly_cli/app.py b/apps/cli/src/groundly_cli/app.py
--- a/apps/cli/src/groundly_cli/app.py
+++ b/apps/cli/src/groundly_cli/app.py
@@ -628,7 +628,8 @@ def export(
         _echo(info.sentence)
         for part in info.parts:
             unit = _EXPORT_UNITS.get(part.name, "")
-            _echo(f"  {part.name:<9}  {_format_bytes(part.size):>9}  {part.count} {unit}")
+            size = "" if part.size is None else _format_bytes(part.size)
+            _echo(f"  {part.name:<9}  {size:>9}  {part.count} {unit}")
         if note := _left_out(info.waiting, info.failed):
             _echo(f"{note} They are not in this bundle. Run `groundly index {info.subject}`.")
         replace = yes
diff --git a/apps/server/src/groundly_server/hosts/api.py b/apps/server/src/groundly_server/hosts/api.py
--- a/apps/server/src/groundly_server/hosts/api.py
+++ b/apps/server/src/groundly_server/hosts/api.py
@@ -514,7 +514,8 @@ async def clear_cache(body: CacheClearBody, mediator: FromDishka[Mediator]) -> C
 async def export_info(
     subject: str, mediator: FromDishka[Mediator], parts: str | None = None
 ) -> ExportInfo:
-    """What a bundle of these parts would hold, with each part's size and count."""
+    """What a bundle of these parts would hold: each part's count and the size of the course
+    files. It prepares nothing."""
     found = await mediator.send(GetExportInfo(subject, parts))
     return ExportInfo.model_validate(asdict(found))

diff --git a/apps/server/src/groundly_server/modules/grounding/application/transfer.py b/apps/server/src/groundly_server/modules/grounding/application/transfer.py
--- a/apps/server/src/groundly_server/modules/grounding/application/transfer.py
+++ b/apps/server/src/groundly_server/modules/grounding/application/transfer.py
@@ -386,6 +386,8 @@ class BankTransfer:
             subject, lambda writer: _load(writer, folder, parts), index
         )

-    async def question_count(self, subject: str) -> int:
+    async def counts(self, subject: str) -> MapCounts:
         _, topics = await self._bank.overview(subject)
-        return sum(t.question_count for t in topics)
+        return MapCounts(
+            sum(1 + len(t.subtopics) for t in topics), sum(t.question_count for t in topics)
+        )
diff --git a/apps/server/src/groundly_server/modules/sharing/application.py b/apps/server/src/groundly_server/modules/sharing/application.py
--- a/apps/server/src/groundly_server/modules/sharing/application.py
+++ b/apps/server/src/groundly_server/modules/sharing/application.py
@@ -28,7 +28,7 @@ from opentelemetry import trace

 from groundly_server.infra.threads import run_to_end
 from groundly_server.infra.workers import RagFailed, RagUnavailable
-from groundly_server.modules.grounding import CitationNotFound, UnexportableEvidence
+from groundly_server.modules.grounding import CitationNotFound, MapCounts, UnexportableEvidence
 from groundly_server.modules.jobs import Job, JobFailed
 from groundly_server.modules.sharing.domain import (
     DATA_ENTRIES,
@@ -111,42 +111,129 @@ def _entries(folder: Path, parts: Sequence[str]) -> tuple[Entry, ...]:
     return tuple(found)


-class _Export:
+@dataclass(frozen=True)
+class _Course:
+    subject: str  # as the course spells it
+    title: str | None
+    index: str
+    files: tuple[BundleFile, ...]
+    passages: int
+    left_out: Coverage
+
+
+async def _course(subjects: SubjectFiles, admissions: Admissions, subject: str) -> _Course:
+    """What the course's rows say of a bundle, or the refusal they already show. The caller holds
+    the subject's admission."""
+    manifest = subjects.manifest(subject)
+    if manifest is None:
+        raise SubjectNotFound(subject)
+    # A disk that ignores case answers to any spelling.
+    subject = own_spelling(subject, manifest.name)
+    if (active := admissions.active(subject)) is not None:
+        raise SubjectBusy(*active)
+    course = await subjects.course(subject)
+    materials = sorted(
+        (m for m in course.materials if m.searchable), key=lambda m: (m.source, m.relative_path)
+    )
+    files = tuple(
+        BundleFile(m.source, m.relative_path, m.sha256, m.size, m.pages) for m in materials
+    )
+    # A file name import refuses can still be indexed on this computer.
+    refuse_unimportable(subject, files)
+    return _Course(
+        subject,
+        manifest.title,
+        course.index,
+        files,
+        sum(m.chunks for m in materials),
+        coverage(course.materials),
+    )
+
+
+def _record(files: int, passages: int, size: int) -> None:
+    span = trace.get_current_span()
+    if span.is_recording():
+        span.set_attribute("groundly.count", files)
+        span.set_attribute("groundly.chunks", passages)
+        span.set_attribute("groundly.bytes", size)
+        span.set_attribute("groundly.outcome", "succeeded")
+
+
+class GetExportInfoHandler:
+    """Answers from the course's rows alone: it prepares nothing and asks RAG nothing. What only
+    the data shows, such as an index that lost a file, the export itself refuses."""
+
+    def __init__(self, subjects: SubjectFiles, map_data: MapData, admissions: Admissions) -> None:
+        self._subjects = subjects
+        self._map = map_data
+        self._admissions = admissions
+
+    async def handle(self, q: GetExportInfo) -> ExportSummary:
+        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
+        async with self._admissions.admission(subject):
+            course = await _course(self._subjects, self._admissions, subject)
+            bank = await self._map.counts(course.subject) if "map" in parts else MapCounts(0, 0)
+        size = sum(f.size for f in course.files)
+        counts = {
+            "materials": len(course.files),
+            "index": course.passages,
+            "map": bank.topics,
+            "questions": bank.questions,
+        }
+        _record(len(course.files), course.passages, size)
+        return ExportSummary(
+            f"{course.subject}.groundly",
+            course.subject,
+            tuple(ExportPart(p, size if p == "materials" else None, counts[p]) for p in parts),
+            sentence(course.subject, parts),
+            course.left_out.waiting,
+            course.left_out.failed,
+        )
+
+
+class ExportBundleHandler:
     def __init__(
         self,
         subjects: SubjectFiles,
         map_data: MapData,
         passages: Passages,
         admissions: Admissions,
+        bundles: Bundles,
     ) -> None:
         self._subjects = subjects
         self._map = map_data
         self._passages = passages
         self._admissions = admissions
+        self._bundles = bundles
+
+    async def handle(self, q: ExportBundle) -> Exported:
+        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
+        try:
+            folder, bundle, roots = await self._gather(subject, parts)
+            # The admission is released: copying the files can take long.
+            try:
+                target = folder / f"{bundle.subject}.groundly"
+                failed = await run_to_end(self._bundles.write, target, bundle, folder, roots)
+                if failed:
+                    raise MaterialsUnavailable(subject, failed)
+                size = target.stat().st_size
+            except BaseException:
+                _remove(folder)
+                raise
+        except OSError as e:
+            raise _write_failure(subject, e) from None
+        _record(len(bundle.files), bundle.passages, size)
+        return Exported(target, target.name, size, partial(_remove, folder))

     async def _gather(
         self, subject: str, parts: tuple[str, ...]
-    ) -> tuple[Path, BundleManifest, dict[str, Path], Coverage]:
-        """A new staging folder holding the data entries, the manifest, each source's folder and
-        the count of files left out, all read under the subject's admission. A refusal leaves
-        no folder."""
+    ) -> tuple[Path, BundleManifest, dict[str, Path]]:
+        """A new staging folder holding the data entries, the manifest and each source's folder,
+        all read under the subject's admission. A refusal leaves no folder."""
         async with self._admissions.admission(subject):
-            manifest = self._subjects.manifest(subject)
-            if manifest is None:
-                raise SubjectNotFound(subject)
-            # A disk that ignores case answers to any spelling.
-            subject = own_spelling(subject, manifest.name)
-            if (active := self._admissions.active(subject)) is not None:
-                raise SubjectBusy(*active)
-            course = await self._subjects.course(subject)
-            rows = course.materials
-            materials = sorted(
-                (m for m in rows if m.searchable), key=lambda m: (m.source, m.relative_path)
-            )
+            course = await _course(self._subjects, self._admissions, subject)
+            subject, files = course.subject, course.files
             roots = {s.name: s.path for s in self._subjects.sources(subject)}
-            files = tuple(
-                BundleFile(m.source, m.relative_path, m.sha256, m.size, m.pages) for m in materials
-            )
             folder = self._subjects.transfer("export")
             try:
                 reply = await self._export_passages(subject, course.index, folder, files, parts)
@@ -159,7 +246,7 @@ class _Export:
                         raise NotExportable(subject, cause) from None
                 bundle = BundleManifest(
                     subject=subject,
-                    title=manifest.title,
+                    title=course.title,
                     parts=parts,
                     files=files,
                     entries=await run_to_end(_entries, folder, parts),
@@ -172,8 +259,6 @@ class _Export:
                     written_at=datetime.now(UTC).isoformat(),
                     groundly_version=VERSION,
                 )
-                # A file name import refuses can still be indexed on this computer.
-                refuse_unimportable(subject, files)
                 try:
                     read_manifest(manifest_bytes(bundle))
                 except InvalidBundle as e:
@@ -181,7 +266,7 @@ class _Export:
             except BaseException:
                 _remove(folder)
                 raise
-        return folder, bundle, roots, coverage(rows)
+        return folder, bundle, roots

     async def _export_passages(
         self,
@@ -209,88 +294,6 @@ class _Export:
         return reply


-def _record(bundle: BundleManifest, size: int) -> None:
-    span = trace.get_current_span()
-    if span.is_recording():
-        span.set_attribute("groundly.count", len(bundle.files))
-        span.set_attribute("groundly.chunks", bundle.passages)
-        span.set_attribute("groundly.bytes", size)
-        span.set_attribute("groundly.outcome", "succeeded")
-
-
-def _summary(bundle: BundleManifest, left_out: Coverage) -> ExportSummary:
-    counts = {
-        "materials": len(bundle.files),
-        "index": bundle.passages,
-        "map": bundle.topics,
-        "questions": bundle.questions,
-    }
-    sizes = {e.path: e.size for e in bundle.entries}
-    parts = tuple(
-        ExportPart(
-            part,
-            sum(f.size for f in bundle.files)
-            if part == "materials"
-            else sum(sizes[path] for path in DATA_ENTRIES[part]),
-            counts[part],
-        )
-        for part in bundle.parts
-    )
-    return ExportSummary(
-        f"{bundle.subject}.groundly",
-        bundle.subject,
-        parts,
-        sentence(bundle.subject, bundle.parts),
-        left_out.waiting,
-        left_out.failed,
-    )
-
-
-class GetExportInfoHandler(_Export):
-    async def handle(self, q: GetExportInfo) -> ExportSummary:
-        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
-        try:
-            folder, bundle, _, left_out = await self._gather(subject, parts)
-        except OSError as e:
-            raise _write_failure(subject, e) from None
-        _remove(folder)
-        summary = _summary(bundle, left_out)
-        _record(bundle, sum(p.size for p in summary.parts))
-        return summary
-
-
-class ExportBundleHandler(_Export):
-    def __init__(
-        self,
-        subjects: SubjectFiles,
-        map_data: MapData,
-        passages: Passages,
-        admissions: Admissions,
-        bundles: Bundles,
-    ) -> None:
-        super().__init__(subjects, map_data, passages, admissions)
-        self._bundles = bundles
-
-    async def handle(self, q: ExportBundle) -> Exported:
-        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
-        try:
-            folder, bundle, roots, _ = await self._gather(subject, parts)
-            # The admission is released: copying the files can take long.
-            try:
-                target = folder / f"{bundle.subject}.groundly"
-                failed = await run_to_end(self._bundles.write, target, bundle, folder, roots)
-                if failed:
-                    raise MaterialsUnavailable(subject, failed)
-                size = target.stat().st_size
-            except BaseException:
-                _remove(folder)
-                raise
-        except OSError as e:
-            raise _write_failure(subject, e) from None
-        _record(bundle, size)
-        return Exported(target, target.name, size, partial(_remove, folder))
-
-
 # A cancel RAG gets before it has registered the build is lost, so it is sent again this often.
 _CANCEL_AGAIN_SECONDS = 0.5
 # A stopping Core waits half a second for the job; a cancel to RAG must fit in that.
@@ -363,7 +366,7 @@ class GetImportInfoHandler:
             written_at=bundle.written_at,
             groundly_version=bundle.groundly_version,
             exists=exists,
-            existing_questions=await self._map.question_count(target) if exists else 0,
+            existing_questions=(await self._map.counts(target)).questions if exists else 0,
         )


diff --git a/apps/server/src/groundly_server/modules/sharing/domain.py b/apps/server/src/groundly_server/modules/sharing/domain.py
--- a/apps/server/src/groundly_server/modules/sharing/domain.py
+++ b/apps/server/src/groundly_server/modules/sharing/domain.py
@@ -463,10 +463,11 @@ class NotExportable(RuntimeError):

 @dataclass(frozen=True)
 class ExportPart:
-    """What one part adds to a bundle: its bytes before compression, and how many things."""
+    """What one part adds to a bundle: how many things and, for the course files, their bytes.
+    Another part's size is known only once it is prepared."""

     name: str
-    size: int
+    size: int | None
     count: int


@@ -476,7 +477,7 @@ class ExportSummary:
     subject: str
     parts: tuple[ExportPart, ...]
     sentence: str
-    waiting: int  # files the bundle lacks, counted when it was gathered
+    waiting: int  # files the bundle lacks, counted when its rows were read
     failed: int


diff --git a/apps/server/src/groundly_server/modules/sharing/ports.py b/apps/server/src/groundly_server/modules/sharing/ports.py
--- a/apps/server/src/groundly_server/modules/sharing/ports.py
+++ b/apps/server/src/groundly_server/modules/sharing/ports.py
@@ -64,7 +64,10 @@ class MapData(Protocol):
         index: str | None,
     ) -> MapCounts: ...

-    async def question_count(self, subject: str) -> int: ...
+    async def counts(self, subject: str) -> MapCounts:
+        """What the course's rows hold. A course without a map counts nothing, and no file is
+        created for it."""
+        ...


 class Passages(Protocol):
diff --git a/docs/v2/parity.md b/docs/v2/parity.md
--- a/docs/v2/parity.md
+++ b/docs/v2/parity.md
@@ -51,7 +51,7 @@ Every v1 capability at `d4cc0fb`, the v2 phase that ports, redesigns or retires
 | `POST /api/runs/stop` | api | groundly/web/app.py, groundly/web/runs.py | 8 | redesigned | 8a spec: `POST /api/jobs/{id}/cancel` stops a working run | `tests/integration/test_runs.py::test_cancelling_a_working_run_ends_it_cancelled_and_leaves_no_agent`, `tests/bridge/test_session.py::test_a_stop_after_the_result_ends_the_run_once`, `tests/server/test_run_handlers.py::test_a_stop_racing_a_violation_keeps_the_gate_writes`, `tests/e2e/test_confined_run.py::test_stopping_a_confined_run_leaves_no_process_and_no_folder` |
 | `GET /api/runs/stream` | api | groundly/web/app.py, groundly/web/runs.py | 8 | redesigned | 8a spec: one `GET /api/events` stream for jobs and runs; it says what changed and the page reads the state | `tests/integration/test_events.py::test_a_run_reports_its_steps_and_its_summary`, `tests/integration/test_events.py::test_a_client_that_reconnects_reads_the_state_and_misses_nothing`, `tests/integration/test_events.py::test_a_client_that_never_reads_is_let_go_and_delays_nothing`, `tests/browser/test_jobs_panel.py::test_the_panel_recovers_after_core_restarts` |
 | `GET /api/subjects/{subject}/export` | api | groundly/web/app.py, groundly/core/bundle.py | 9 | redesigned | 9a spec: `?parts=` replaces `?materials=`; a streamed `GET` of a bundle that is complete in staging before the first byte; refused while the subject has a queued or running job, with `index` when the index does not hold a listed file at its recorded revision, and with `materials` when a file is missing, unplugged or no longer the listed revision | `tests/integration/test_export_http.py::test_an_export_is_a_zip_of_the_expected_entries`, `tests/server/test_export.py::test_a_busy_subject_is_refused`, `tests/server/test_export.py::test_an_index_that_lost_files_is_named`, `tests/server/test_export.py::test_a_missing_file_an_unplugged_source_and_a_changed_file_refuse_materials`, `tests/security/test_perimeter.py::test_the_export_routes_refuse_a_cross_site_get_and_a_foreign_host` |
-| `GET /api/subjects/{subject}/export/info` | api | groundly/web/app.py | 9 | redesigned | 9a spec: takes `?parts=` and returns the file name, each part's size and count and the sentence to show | `tests/server/test_export.py::test_info_reports_sizes_and_counts_and_leaves_nothing_behind`, `tests/security/test_perimeter.py::test_the_export_routes_refuse_a_cross_site_get_and_a_foreign_host` |
+| `GET /api/subjects/{subject}/export/info` | api | groundly/web/app.py | 9 | redesigned | 9a spec: takes `?parts=` and returns the file name, each part's count, the size of the course files and the sentence to show; `bundle-fixes`: it reads only the course's rows and prepares nothing | `tests/server/test_export.py::test_info_answers_from_the_rows_alone`, `tests/integration/test_export_http.py::test_info_counts_what_the_bundle_holds_without_asking_rag`, `tests/security/test_perimeter.py::test_the_export_routes_refuse_a_cross_site_get_and_a_foreign_host` |
 | `GET /api/backup` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | `backup-hourly-page` | |
 | `POST /api/backup/run` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | `backup-restore`, as `POST /api/backup` | |
 | `POST /api/backup/settings` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | `backup-hourly-page` | |
diff --git a/packages/contracts/src/groundly_contracts/api.py b/packages/contracts/src/groundly_contracts/api.py
--- a/packages/contracts/src/groundly_contracts/api.py
+++ b/packages/contracts/src/groundly_contracts/api.py
@@ -390,7 +390,7 @@ class Removed(_Strict):

 class ExportPart(_Strict):
     name: str
-    size: int
+    size: int | None  # the course files' bytes; null for a part that isn't prepared yet
     count: int


```

- [x] **Step 4: Regenerate the API document and its types.** Only `openapi.json` and `schema.d.ts` may change; the page isn't rebuilt.

```sh
uv run --locked python -m tooling.export_openapi
(cd apps/ui && pnpm install --frozen-lockfile && pnpm run gen:api && pnpm run check)
```

Expected: 0 errors from `svelte-check`.

- [x] **Step 5: Run the tests and the checks.** The test lines don't depend on each other and may run at the same time.

```sh
uv run --locked pytest -q tests/server/test_export.py tests/server/test_import.py tests/server/test_bank_transfer.py tests/cli/test_cli.py
uv run --locked pytest -q tests/integration/test_export_http.py tests/integration/test_import_http.py
uv run --locked pytest -q tests/security/test_perimeter.py tests/security/test_trace_privacy.py
uv run --locked pytest -q tests/architecture/test_parity_matrix.py tests/architecture/test_openapi_drift.py tests/architecture/test_sharing_ownership.py
uv run --locked --all-packages ruff check src apps packages services tests
uv run --locked ruff format --check apps/cli/src/groundly_cli/app.py apps/server/src/groundly_server/hosts/api.py apps/server/src/groundly_server/modules/grounding/application/transfer.py apps/server/src/groundly_server/modules/sharing/application.py apps/server/src/groundly_server/modules/sharing/domain.py apps/server/src/groundly_server/modules/sharing/ports.py packages/contracts/src/groundly_contracts/api.py tests/cli/test_cli.py tests/integration/test_export_http.py tests/server/test_bank_transfer.py tests/server/test_export.py tests/server/test_import.py
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages lint-imports --no-cache
```

Expected: all pass.

- [x] **Step 6: Commit.** Stage the files named above.

```sh
git commit -m "fix: answer the export info from the course's rows"
```

### Task 4: Record items in batches, delete staging off the loop, keep a cancel a cancel

Items 5 and 7 (the named sentences and the cancel that RAG doesn't answer).

**Files:**
- Modify: `apps/server/src/groundly_server/modules/jobs/{ports,adapters,application}.py`, `apps/server/src/groundly_server/modules/sharing/application.py`, `apps/server/src/groundly_server/container.py`
- Test: `tests/server/fakes.py`, `tests/server/test_import.py`, `tests/server/test_jobs_store.py`, `tests/server/test_job_runner.py`, `tests/server/test_run_lane.py`; run also `tests/server/test_handlers.py`, `tests/integration/test_import_http.py`

**Interfaces:**
- Produces: `JobStore.add_items(job_id: int, outcomes: Sequence[FileOutcome], at: str) -> None`, one transaction, which replaces `add_item`; `ImportExecutor.run(subject, path, replace, on_outcomes, cancel)` and `RunImportJob(subject, path, replace, on_outcomes, cancel)`, where `on_outcomes` takes a sequence; `sharing.application._RECORDED_AT_ONCE = 500`.
- `IndexExecutor.run` keeps `on_outcome`, one file at a time.

`run_to_end` lets the deleting thread finish even when the job is cancelled, and the condition `placing or not stopping` stays. The changed doubles are `InMemoryJobStore.add_items`, `ScriptedImporter.run` and `FakeImports.run`.

- [ ] **Step 1: Write the tests.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=4 -v n=1 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/tests/server/fakes.py b/tests/server/fakes.py
--- a/tests/server/fakes.py
+++ b/tests/server/fakes.py
@@ -180,8 +180,8 @@ class InMemoryJobStore:
     async def unfinished(self) -> list[Job]:
         return [replace(j) for j in self.jobs.values() if j.state not in FINISHED]

-    async def add_item(self, job_id: int, outcome: FileOutcome, at: str) -> None:
-        self.outcomes.setdefault(job_id, []).append(outcome)
+    async def add_items(self, job_id: int, outcomes: Sequence[FileOutcome], at: str) -> None:
+        self.outcomes.setdefault(job_id, []).extend(outcomes)

     async def items(self, job_id: int) -> list[FileOutcome]:
         return list(self.outcomes.get(job_id, []))
diff --git a/tests/server/test_import.py b/tests/server/test_import.py
--- a/tests/server/test_import.py
+++ b/tests/server/test_import.py
@@ -7,6 +7,7 @@ import dataclasses
 import errno
 import logging
 import os
+import shutil
 import sqlite3
 import threading
 import time
@@ -21,13 +22,15 @@ from groundly_contracts.rag import (
     RagCitationPlace,
     RagTransferBuild,
 )
+from groundly_server import container
 from groundly_server.container import DispatchingImporter
 from groundly_server.infra.subject_db import SubjectDatabase
-from groundly_server.infra.workers import RagFailed
-from groundly_server.modules.grounding import MapCounts
+from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
+from groundly_server.modules.grounding import InvalidMapData, MapCounts
 from groundly_server.modules.grounding.adapters import SqlBankStore, SqlTransferStore
 from groundly_server.modules.grounding.application import BankTransfer, CitationLookup
 from groundly_server.modules.grounding.domain import LookupFile, Wanted
+from groundly_server.modules.jobs import JobFailed
 from groundly_server.modules.jobs.adapters import SqlJobStore
 from groundly_server.modules.jobs.application import JobRunner
 from groundly_server.modules.sharing import (
@@ -37,6 +40,7 @@ from groundly_server.modules.sharing import (
     GetImportInfo,
     InvalidBundle,
     adapters,
+    application,
 )
 from groundly_server.modules.sharing.adapters import ZipBundles
 from groundly_server.modules.sharing.application import (
@@ -226,8 +230,8 @@ def _job(rig: _Rig) -> RunImportJobHandler:


 async def _run(rig: _Rig, path: Path, subject="apd", replace=False, cancel=None, outcomes=None):
-    async def record(outcome):
-        outcomes.append(outcome)
+    async def record(batch):
+        outcomes.extend(batch)

     return await _job(rig).handle(
         RunImportJob(
@@ -562,6 +566,24 @@ async def test_a_cancel_between_two_files_places_nothing(tmp_path):
     assert not _placed(rig) and rig.staging() == []


+@pytest.mark.parametrize(
+    "failure",
+    [RagFailed("no answer within 60 s"), RagUnavailable(), IndexNotBuilt("apd")],
+    ids=lambda failure: type(failure).__name__,
+)
+async def test_a_lookup_that_breaks_after_a_cancel_reads_cancelled(tmp_path, failure):
+    rig = _Rig(tmp_path)
+    cancel = asyncio.Event()
+
+    def fail():
+        cancel.set()
+        raise failure
+
+    rig.hooks["citations"] = fail
+    assert await _run(rig, sound_bundle(tmp_path), cancel=cancel) is True
+    assert not _placed(rig) and rig.staging() == []
+
+
 STEPS = ["extract", "stage", "load", "build", "rows", "citations", "place"]


@@ -663,6 +685,25 @@ async def test_a_stopping_core_cancels_the_build_and_leaves_the_staging(tmp_path
     assert rig.staging() == []


+async def test_core_answers_while_staging_is_deleted(tmp_path, monkeypatch):
+    rig = _Rig(tmp_path)
+    deleting, release = threading.Event(), threading.Event()
+    real = shutil.rmtree
+
+    def slow(path, **options):
+        deleting.set()
+        assert release.wait(5), "the event loop was blocked"
+        real(path, **options)
+
+    monkeypatch.setattr(application.shutil, "rmtree", slow)
+    run = asyncio.create_task(_run(rig, sound_bundle(tmp_path)))
+    assert await asyncio.to_thread(deleting.wait, 5)
+    assert not run.done()
+    release.set()
+    assert await run is False
+    assert _placed(rig) and rig.staging() == []
+
+
 async def test_the_items_are_the_file_list(tmp_path):
     rig = _Rig(tmp_path)
     outcomes: list = []
@@ -728,6 +769,15 @@ class _Container:
         return await _job(self.rig).handle(message)


+async def _ended(store: SqlJobStore, job_id: int):
+    for _ in range(1000):
+        found = await store.get(job_id)
+        if found.state not in ("queued", "running", "cancelling"):
+            break
+        await asyncio.sleep(0.01)
+    return found
+
+
 async def _as_job(rig: _Rig, path: Path, caplog, replace: bool = False) -> str:
     """The error jobs.db keeps for an import of `path` run by the real executor and runner."""
     store = SqlJobStore(rig.home / "jobs.db")
@@ -735,16 +785,70 @@ async def _as_job(rig: _Rig, path: Path, caplog, replace: bool = False) -> str:
     await runner.start()
     with caplog.at_level(logging.DEBUG):
         job = await runner.enqueue_import("apd", str(path), replace)
-        for _ in range(1000):
-            found = await store.get(job.id)
-            if found.state not in ("queued", "running"):
-                break
-            await asyncio.sleep(0.01)
+        found = await _ended(store, job.id)
         await runner.shutdown()
     assert found.state == "failed", found
     return found.error


+@pytest.mark.parametrize("silent", ["fails", "hangs"])
+async def test_a_cancel_rag_never_answers_still_ends_the_job_as_cancelled(tmp_path, silent):
+    rig = _Rig(tmp_path)
+    building, broken = asyncio.Event(), asyncio.Event()
+    asked: list[str] = []
+
+    async def build(request):
+        building.set()
+        await broken.wait()
+        raise RagUnavailable("the RAG service stopped answering")
+
+    async def cancel(operation):
+        asked.append(operation)
+        if len(asked) == 2:
+            broken.set()
+        if silent == "hangs":
+            await asyncio.sleep(3600)
+        raise RagFailed("no answer")
+
+    rig.build_index, rig.cancel = build, cancel  # pyrefly: ignore
+    store = SqlJobStore(rig.home / "jobs.db")
+    runner = JobRunner(store, None, DispatchingImporter(_Container(rig)))
+    await runner.start()
+    job = await runner.enqueue_import("apd", str(sound_bundle(tmp_path)), False)
+    await asyncio.wait_for(building.wait(), 10)
+    await runner.cancel(job.id)
+    found = await _ended(store, job.id)
+    await runner.shutdown()
+    assert (found.state, found.error) == ("cancelled", None)
+    assert not _placed(rig) and rig.staging() == []
+
+
+async def test_a_cancel_while_the_items_are_recorded_places_nothing(tmp_path, monkeypatch):
+    monkeypatch.setattr(application, "_RECORDED_AT_ONCE", 2)
+    rig = _Rig(tmp_path)
+
+    class CancelledAtTheSecondBatch(SqlJobStore):
+        batches = 0
+
+        async def add_items(self, job_id, outcomes, at):
+            await super().add_items(job_id, outcomes, at)
+            self.batches += 1
+            if self.batches == 2:
+                await runner.cancel(job_id)
+
+    store = CancelledAtTheSecondBatch(rig.home / "jobs.db")
+    runner = JobRunner(store, None, DispatchingImporter(_Container(rig)))
+    await runner.start()
+    files = tuple(BundleFile(SOURCE, f"n{n}.md", SHA, len(FILE), None) for n in range(7))
+    path = sound_bundle(tmp_path, parts=("index",), files=files, passages=7 * len(TEXTS))
+    job = await runner.enqueue_import("apd", str(path), False)
+    found = await _ended(store, job.id)
+    await runner.shutdown()
+    assert found.state == "cancelled"
+    assert [o.relative_path for o in await store.items(job.id)] == [f"n{n}.md" for n in range(4)]
+    assert not _placed(rig) and rig.staging() == []
+
+
 async def test_a_full_disk_fails_the_job_and_places_nothing(tmp_path, caplog):
     rig = _Rig(tmp_path)

@@ -830,15 +934,36 @@ async def test_a_subject_that_could_not_be_put_back_is_said_to_be_set_aside(
     assert rig.registry.manifest("apd").title == "Mine"


-async def test_a_named_failure_keeps_its_sentence(tmp_path, caplog):
+@pytest.mark.parametrize(
+    "refusal",
+    [
+        InvalidBundle("bundle.json says 3 topics; the bundle holds 2"),
+        InvalidMapData("map/topics.jsonl", 2, "position: Field required"),
+        BundleNotFound(Path("/b/apd.groundly")),
+        SubjectExists("apd", "APD"),
+        LeftoverSubjectData(Path("subjects/apd")),
+        ReplacedSubjectSetAside("apd", OSError(13, "denied")),
+        SourcesFileInvalid(Path("manifest.json"), "manifest", "not JSON"),
+        SubjectBusy("apd", 7, "running"),
+        RagFailed("built with bge-m3 at revision X; this Groundly uses revision Y"),
+        RagUnavailable("the RAG service did not start"),
+        JobFailed("the index build was stopped before it finished"),
+    ],
+    ids=lambda refusal: type(refusal).__name__,
+)
+async def test_a_failed_import_keeps_the_named_sentence(tmp_path, caplog, refusal):
     rig = _Rig(tmp_path)

     def refuse():
-        raise RagFailed("built with bge-m3 at revision X; this Groundly uses revision Y")
+        raise refusal

     rig.hooks["build"] = refuse
-    error = await _as_job(rig, sound_bundle(tmp_path), caplog)
-    assert error == "built with bge-m3 at revision X; this Groundly uses revision Y"
+    assert await _as_job(rig, sound_bundle(tmp_path), caplog) == str(refusal)
+
+
+def test_every_named_import_failure_is_tested():
+    [mark] = test_a_failed_import_keeps_the_named_sentence.pytestmark
+    assert {type(r) for r in mark.args[1]} == set(container._IMPORT_CAUSES)


 async def test_another_case_of_a_subject_is_refused_on_a_disk_that_tells_case_apart(tmp_path):
diff --git a/tests/server/test_job_runner.py b/tests/server/test_job_runner.py
--- a/tests/server/test_job_runner.py
+++ b/tests/server/test_job_runner.py
@@ -90,7 +90,7 @@ class ScriptedImporter:
         self.calls: list[tuple] = []
         self.entered = asyncio.Event()

-    async def run(self, subject, path, replace, on_outcome, cancel) -> bool:
+    async def run(self, subject, path, replace, on_outcomes, cancel) -> bool:
         self.calls.append((subject, path, replace))
         self.entered.set()
         return False if self.step is None else await self.step(cancel)
diff --git a/tests/server/test_jobs_store.py b/tests/server/test_jobs_store.py
--- a/tests/server/test_jobs_store.py
+++ b/tests/server/test_jobs_store.py
@@ -33,9 +33,10 @@ async def test_store_round_trip_and_unfinished(tmp_path):
     await store.save(a)
     assert [j.id for j in await store.unfinished()] == [2]

-    await store.add_item(a.id, outcome("b.pdf"), "t")
-    await store.add_item(a.id, outcome("a.pdf"), "t")
-    assert [o.relative_path for o in await store.items(a.id)] == ["b.pdf", "a.pdf"]
+    await store.add_items(a.id, [outcome("b.pdf"), outcome("a.pdf")], "t")
+    await store.add_items(a.id, [], "t")
+    await store.add_items(a.id, [outcome("0.pdf")], "t")
+    assert [o.relative_path for o in await store.items(a.id)] == ["b.pdf", "a.pdf", "0.pdf"]
     assert await store.items(b.id) == []


@@ -133,18 +134,20 @@ async def test_cache_outcomes_and_warnings_persist_atomically_and_reject_malform
     store = SqlJobStore(tmp_path / "jobs.db")
     job = await store.add(Job("index", "os", None, created_at="t1"))
     job.start("t2")
-    await store.add_item(
+    await store.add_items(
         job.id,
-        FileOutcome(
-            source="s",
-            relative_path="a.pdf",
-            status="indexed",
-            pages=1,
-            chunks=2,
-            error=None,
-            cache=CacheStats(hits=0, misses=1, corrupt=1, write_failures=0),
-            cache_warnings=["cache_corrupt"],
-        ),
+        [
+            FileOutcome(
+                source="s",
+                relative_path="a.pdf",
+                status="indexed",
+                pages=1,
+                chunks=2,
+                error=None,
+                cache=CacheStats(hits=0, misses=1, corrupt=1, write_failures=0),
+                cache_warnings=["cache_corrupt"],
+            )
+        ],
         "t2",
     )
     job.finish(
@@ -384,7 +387,7 @@ async def test_a_failed_write_leaves_no_names_in_the_log(tmp_path, caplog):
         error=None,
     )
     try:
-        await store.add_item(job.id, secret, "t")
+        await store.add_items(job.id, [secret], "t")
     except Exception:
         logging.getLogger("test").exception("could not record")

@@ -399,7 +402,7 @@ async def test_file_counts_count_read_and_failed_only(tmp_path):
     statuses = ("indexed", "indexed", "unchanged", "skipped", "missing", "failed")
     for number, status in enumerate(statuses):
         item = outcome(f"{number}.pdf").model_copy(update={"status": status})
-        await store.add_item(job.id, item, "t")
+        await store.add_items(job.id, [item], "t")

     assert await store.file_counts([job.id, empty.id]) == {job.id: (2, 1)}
     assert await store.file_counts([]) == {}
@@ -410,9 +413,8 @@ async def test_a_file_cause_is_read_without_paths_and_a_folders_keeps_its_own(tm
     job = await store.add(Job("index", "os", None, created_at="t1"))
     moved = "the folder now leads to /srv/course — link that folder itself instead"
     for path, error in (("a.pdf", "parser failed: /srv/staging/a.pdf"), (".", moved)):
-        await store.add_item(
-            job.id, outcome(path).model_copy(update={"status": "failed", "error": error}), "t"
-        )
+        failed = outcome(path).model_copy(update={"status": "failed", "error": error})
+        await store.add_items(job.id, [failed], "t")
     file, folder = [o.error for o in await store.items(job.id)]
     assert file.startswith("an earlier version")
     assert folder == moved
diff --git a/tests/server/test_run_lane.py b/tests/server/test_run_lane.py
--- a/tests/server/test_run_lane.py
+++ b/tests/server/test_run_lane.py
@@ -140,7 +140,7 @@ class FakeImports:
     def __init__(self) -> None:
         self.entered, self.release = asyncio.Event(), asyncio.Event()

-    async def run(self, subject, path, replace, on_outcome, cancel) -> bool:
+    async def run(self, subject, path, replace, on_outcomes, cancel) -> bool:
         self.entered.set()
         await self.release.wait()
         return False
```

- [ ] **Step 2: Watch them fail.**

```sh
uv run --locked pytest -q --continue-on-collection-errors tests/server/test_import.py tests/server/test_jobs_store.py tests/server/test_job_runner.py tests/server/test_run_lane.py
```

Expected: 26 failed: `add_items` doesn't exist, the build or lookup that breaks after a cancel reads failed, and the deletion blocks the event loop.

`test_a_failed_import_keeps_the_named_sentence` passes at once. To see it fail, remove `BundleNotFound` from `_IMPORT_CAUSES` in `container.py`, run it together with `test_every_named_import_failure_is_tested`, and restore the line.

- [ ] **Step 3: Write the code.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=4 -v n=2 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/apps/server/src/groundly_server/container.py b/apps/server/src/groundly_server/container.py
--- a/apps/server/src/groundly_server/container.py
+++ b/apps/server/src/groundly_server/container.py
@@ -4,12 +4,12 @@ import asyncio
 import errno
 import logging
 import sqlite3
-from collections.abc import Mapping
+from collections.abc import Awaitable, Callable, Mapping, Sequence
 from typing import cast

 from dishka import AnyOf, AsyncContainer, Provider, Scope, provide
 from groundly_contracts.acp import Flow, Option, ToolState
-from groundly_contracts.api import JobEvent, RunEvent
+from groundly_contracts.api import FileOutcome, JobEvent, RunEvent
 from groundly_telemetry import TraceReader
 from mediary import Mediator
 from mediary.ext.dishka import MediaryProvider
@@ -487,13 +487,15 @@ class DispatchingImporter:
         subject: str,
         path: str,
         replace: bool,
-        on_outcome: OnOutcome | None,
+        on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None,
         cancel: asyncio.Event,
     ) -> bool:
         try:
             async with self._container() as scope:
                 mediator = await scope.get(Mediator)
-                return await mediator.send(RunImportJob(subject, path, replace, on_outcome, cancel))
+                return await mediator.send(
+                    RunImportJob(subject, path, replace, on_outcomes, cancel)
+                )
         except _IMPORT_CAUSES as error:
             raise JobFailed(str(error)) from None
         except Exception as error:  # noqa: BLE001 - its text must reach no log or job
diff --git a/apps/server/src/groundly_server/modules/jobs/adapters.py b/apps/server/src/groundly_server/modules/jobs/adapters.py
--- a/apps/server/src/groundly_server/modules/jobs/adapters.py
+++ b/apps/server/src/groundly_server/modules/jobs/adapters.py
@@ -241,7 +241,9 @@ class SqlJobStore:

         return await run_unit_of_work(work)

-    async def add_item(self, job_id: int, outcome: FileOutcome, at: str) -> None:
+    async def add_items(self, job_id: int, outcomes: Sequence[FileOutcome], at: str) -> None:
+        if not outcomes:
+            return
         engine = self._engine()

         def work(check) -> None:
@@ -253,19 +255,23 @@ class SqlJobStore:
                     .limit(1)
                 ).scalar()
                 conn.execute(
-                    insert(items_table).values(
-                        job_id=job_id,
-                        seq=(seq or 0) + 1,
-                        source=outcome.source,
-                        relative_path=outcome.relative_path,
-                        status=outcome.status,
-                        pages=outcome.pages,
-                        chunks=outcome.chunks,
-                        error=outcome.error,
-                        at=at,
-                        cache_stats=outcome.cache.model_dump(),
-                        cache_warnings=list(outcome.cache_warnings),
-                    )
+                    insert(items_table),
+                    [
+                        {
+                            "job_id": job_id,
+                            "seq": number,
+                            "source": outcome.source,
+                            "relative_path": outcome.relative_path,
+                            "status": outcome.status,
+                            "pages": outcome.pages,
+                            "chunks": outcome.chunks,
+                            "error": outcome.error,
+                            "at": at,
+                            "cache_stats": outcome.cache.model_dump(),
+                            "cache_warnings": list(outcome.cache_warnings),
+                        }
+                        for number, outcome in enumerate(outcomes, (seq or 0) + 1)
+                    ],
                 )
                 check()

diff --git a/apps/server/src/groundly_server/modules/jobs/application.py b/apps/server/src/groundly_server/modules/jobs/application.py
--- a/apps/server/src/groundly_server/modules/jobs/application.py
+++ b/apps/server/src/groundly_server/modules/jobs/application.py
@@ -6,7 +6,7 @@ working job across both, the index lane first. Jobs never restart on their own."
 import asyncio
 import logging
 import os
-from collections.abc import Callable, Mapping
+from collections.abc import Callable, Mapping, Sequence
 from dataclasses import dataclass, field, replace
 from datetime import UTC, datetime
 from pathlib import Path
@@ -681,10 +681,13 @@ class JobRunner:
                 del self._queued[job.subject.casefold()]
             link = self._links.pop(job_id, None)

-        async def record(outcome: FileOutcome) -> None:
-            await self._store.add_item(job_id, outcome, self._now())
+        async def record(outcomes: Sequence[FileOutcome]) -> None:
+            await self._store.add_items(job_id, outcomes, self._now())
             await self._announce(job)

+        async def record_one(outcome: FileOutcome) -> None:
+            await record([outcome])
+
         links = (link,) if link is not None else ()
         with traced(
             "job",
@@ -712,7 +715,7 @@ class JobRunner:
                             job.subject,
                             index_of(job),
                             job.sources,
-                            record,
+                            record_one,
                             self._cancel,
                             mirror=params.get("mirror"),
                         )
diff --git a/apps/server/src/groundly_server/modules/jobs/ports.py b/apps/server/src/groundly_server/modules/jobs/ports.py
--- a/apps/server/src/groundly_server/modules/jobs/ports.py
+++ b/apps/server/src/groundly_server/modules/jobs/ports.py
@@ -42,7 +42,9 @@ class JobStore(Protocol):
         """Queued, running and cancelling jobs."""
         ...

-    async def add_item(self, job_id: int, outcome: FileOutcome, at: str) -> None: ...
+    async def add_items(self, job_id: int, outcomes: Sequence[FileOutcome], at: str) -> None:
+        """Append them in one transaction."""
+        ...

     async def items(self, job_id: int) -> list[FileOutcome]:
         """In the order recorded."""
@@ -77,7 +79,7 @@ class ImportExecutor(Protocol):
         subject: str,
         path: str,
         replace: bool,
-        on_outcome: Callable[[FileOutcome], Awaitable[None]] | None,
+        on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None,
         cancel: asyncio.Event,
     ) -> bool:
         """True when it stopped on the cancel. Raises JobFailed with the cause."""
@@ -94,7 +96,7 @@ class RunExecutor(Protocol):

 class JobEvents(Protocol):
     async def changed(self, job: Job) -> None:
-        """Called after every saved change and every recorded file."""
+        """Called after every saved change and all files recorded at once."""
         ...


diff --git a/apps/server/src/groundly_server/modules/sharing/application.py b/apps/server/src/groundly_server/modules/sharing/application.py
--- a/apps/server/src/groundly_server/modules/sharing/application.py
+++ b/apps/server/src/groundly_server/modules/sharing/application.py
@@ -27,7 +27,7 @@ from mediary.cqrs import Command, Query, command, query
 from opentelemetry import trace

 from groundly_server.infra.threads import run_to_end
-from groundly_server.infra.workers import RagFailed, RagUnavailable
+from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
 from groundly_server.modules.grounding import CitationNotFound, MapCounts, UnexportableEvidence
 from groundly_server.modules.jobs import Job, JobFailed
 from groundly_server.modules.sharing.domain import (
@@ -296,6 +296,8 @@ class ExportBundleHandler:

 # A cancel RAG gets before it has registered the build is lost, so it is sent again this often.
 _CANCEL_AGAIN_SECONDS = 0.5
+# A cancel is noticed between two batches of recorded files.
+_RECORDED_AT_ONCE = 500
 # A stopping Core waits half a second for the job; a cancel to RAG must fit in that.
 _STOPPING_SECONDS = 0.3

@@ -323,7 +325,7 @@ class RunImportJob(Command[bool]):
     subject: str
     path: str
     replace: bool
-    on_outcome: Callable[[FileOutcome], Awaitable[None]] | None
+    on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None
     cancel: asyncio.Event


@@ -478,7 +480,7 @@ class RunImportJobHandler:
         finally:
             # A begun placing has run to its end, so what it left behind can go.
             if placing or not stopping:
-                shutil.rmtree(home, ignore_errors=True)
+                await run_to_end(_remove, home)

     async def _build(self, cmd: RunImportJob, home: Path, manifest: BundleManifest) -> None:
         subject, data = cmd.subject, home / "bundle"
@@ -564,7 +566,11 @@ class RunImportJobHandler:
             dimensions=pin.dimensions,
             kind=manifest.representation_kind,
         )
-        built = await self._cancellable(request, cmd.cancel)
+        try:
+            built = await self._cancellable(request, cmd.cancel)
+        except (RagFailed, RagUnavailable):
+            _check(cmd.cancel)  # a build that broke after the cancel was cancelled
+            raise
         _check(cmd.cancel)  # a cancel can reach RAG too late to show in its reply
         if built.cancelled:
             raise JobFailed("the index build was stopped before it finished")
@@ -601,19 +607,22 @@ class RunImportJobHandler:
         manifest: BundleManifest,
         chunks: dict[tuple[str, str], int] | None,
     ) -> None:
-        if cmd.on_outcome is None:
+        if cmd.on_outcomes is None:
             return
-        for f in manifest.files:
-            await cmd.on_outcome(
-                FileOutcome(
-                    source=f.source,
-                    relative_path=f.relative_path,
-                    status="skipped" if chunks is None else "indexed",
-                    pages=f.pages,
-                    chunks=0 if chunks is None else chunks[f.source, f.relative_path],
-                    error=None,
-                )
+        outcomes = [
+            FileOutcome(
+                source=f.source,
+                relative_path=f.relative_path,
+                status="skipped" if chunks is None else "indexed",
+                pages=f.pages,
+                chunks=0 if chunks is None else chunks[f.source, f.relative_path],
+                error=None,
             )
+            for f in manifest.files
+        ]
+        for start in range(0, len(outcomes), _RECORDED_AT_ONCE):
+            _check(cmd.cancel)
+            await cmd.on_outcomes(outcomes[start : start + _RECORDED_AT_ONCE])

     async def _check_citations(self, cmd: RunImportJob, home: Path, index: str) -> None:
         """Every current citation's text is on the page it names in the built index."""
@@ -625,3 +634,6 @@ class RunImportJobHandler:
                 f"a citation of {path} holds a text the bundle's index doesn't have on the page "
                 "it names"
             ) from None
+        except (RagFailed, RagUnavailable, IndexNotBuilt):
+            _check(cmd.cancel)  # a lookup that broke after the cancel was cancelled
+            raise
```

- [ ] **Step 4: Run the tests and the checks.** The test lines don't depend on each other and may run at the same time.

```sh
uv run --locked pytest -q tests/server/test_import.py tests/server/test_jobs_store.py tests/server/test_job_runner.py tests/server/test_run_lane.py tests/server/test_handlers.py
uv run --locked pytest -q tests/integration/test_import_http.py
uv run --locked --all-packages ruff check src apps packages services tests
uv run --locked ruff format --check apps/server/src/groundly_server/container.py apps/server/src/groundly_server/modules/jobs/adapters.py apps/server/src/groundly_server/modules/jobs/application.py apps/server/src/groundly_server/modules/jobs/ports.py apps/server/src/groundly_server/modules/sharing/application.py tests/server/fakes.py tests/server/test_import.py tests/server/test_job_runner.py tests/server/test_jobs_store.py tests/server/test_run_lane.py
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages lint-imports --no-cache
```

Expected: all pass.

- [ ] **Step 5: Commit.** Stage the files named above.

```sh
git commit -m "fix: record an import in batches and delete its staging off the loop"
```

### Task 5: Say how far a working import is

Items 6 (`progress`) and 47 (the job's DTO).

**Files:**
- Modify: `apps/server/src/groundly_server/modules/jobs/{domain,ports,application}.py`, `apps/server/src/groundly_server/modules/sharing/{ports,adapters,application}.py`, `apps/server/src/groundly_server/container.py`, `apps/server/src/groundly_server/hosts/api.py`, `packages/contracts/src/groundly_contracts/api.py`
- Regenerate: `apps/ui/openapi.json`, `apps/ui/src/lib/api/schema.d.ts`
- Test: `tests/server/test_bundle_reader.py`, `tests/server/test_import.py`, `tests/server/test_jobs_store.py`, `tests/server/test_job_runner.py`, `tests/server/test_run_lane.py`, `tests/integration/test_import_http.py`

**Interfaces:**
- Consumes: `on_outcomes` from Task 4.
- Produces: `Job.progress: tuple[int, int] | None`, never stored and cleared by `finish`, `fail` and `interrupt`; `JobRunner.progress() -> dict[int, tuple[int, int]]`; `Bundles.extract(path, manifest, data, materials, stop, progress)`; a last argument `on_progress: Callable[[int, int], None]` of `ImportExecutor.run` and `RunImportJob`; the DTO `JobProgress(done: int, total: int)` and `JobInfo.progress: JobProgress | None = None`, which `JobDetail` inherits.

The extraction's thread calls `on_progress`. It replaces one tuple, so a reader never sees half of a step. No event is sent and nothing is written per step.

- [ ] **Step 1: Write the tests.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=5 -v n=1 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/tests/integration/test_import_http.py b/tests/integration/test_import_http.py
--- a/tests/integration/test_import_http.py
+++ b/tests/integration/test_import_http.py
@@ -367,6 +367,39 @@ async def _held_build(monkeypatch):
             release.set()


+async def test_a_working_import_says_how_far_it_is_and_an_ended_one_does_not(
+    core, tmp_path, monkeypatch
+):
+    _app, client = core
+    held, release = asyncio.Event(), threading.Event()
+    loop, extract = asyncio.get_running_loop(), ZipBundles.extract
+
+    def slowly(self, path, manifest, data, materials, stop, progress):
+        def step(done, total):
+            progress(done, total)
+            if done:
+                loop.call_soon_threadsafe(held.set)
+                release.wait(10)
+
+        extract(self, path, manifest, data, materials, stop, step)
+
+    monkeypatch.setattr(ZipBundles, "extract", slowly)
+    job = (await _post(client, sound_bundle(tmp_path))).json()
+    try:
+        await asyncio.wait_for(held.wait(), 10)
+        route = f"/api/jobs/{job['id']}"
+        detail = (await client.get(route)).json()
+        [listed] = (await client.get("/api/jobs")).json()["jobs"]
+        cancelled = (await client.post(f"{route}/cancel", json={})).json()
+    finally:
+        release.set()
+    assert 0 < detail["progress"]["done"] < detail["progress"]["total"]
+    assert listed["progress"] == cancelled["progress"] == detail["progress"]
+    assert cancelled["state"] == "cancelling"
+    ended = await wait_job(client, job["id"])
+    assert (ended["state"], ended["progress"]) == ("cancelled", None)
+
+
 async def test_an_index_request_is_refused_while_an_import_is_queued_or_running(
     core, tmp_path, monkeypatch
 ):
diff --git a/tests/server/test_bundle_reader.py b/tests/server/test_bundle_reader.py
--- a/tests/server/test_bundle_reader.py
+++ b/tests/server/test_bundle_reader.py
@@ -52,10 +52,10 @@ def _content(path: Path) -> dict[str, bytes]:
         return {name: bundle.read(name) for name in bundle.namelist() if name != "bundle.json"}


-def _extract(path: Path, tmp_path: Path, stop=_never) -> Path:
+def _extract(path: Path, tmp_path: Path, stop=_never, progress=lambda _done, _total: None) -> Path:
     out = tmp_path / "out"
     manifest = ZipBundles().manifest(path)
-    ZipBundles().extract(path, manifest, out / "data", out / "materials", stop)
+    ZipBundles().extract(path, manifest, out / "data", out / "materials", stop, progress)
     return out


@@ -344,6 +344,17 @@ def test_extraction_never_follows_a_link_already_in_staging(tmp_path, planted):
         assert list(outside.iterdir()) == []


+def test_the_progress_of_an_extraction_never_falls_and_ends_at_the_whole(tmp_path, monkeypatch):
+    monkeypatch.setattr(adapters, "_CHUNK", 7)  # several steps within one entry
+    path, seen = sound_bundle(tmp_path), []
+    _extract(path, tmp_path, progress=lambda *step: seen.append(step))
+    total = sum(size for _, size in expected_entries(ZipBundles().manifest(path)).values())
+    assert {whole for _, whole in seen} == {total}
+    done = [read for read, _ in seen]
+    assert done == sorted(done) and (done[0], done[-1]) == (0, total)
+    assert len(done) > len(expected_entries(ZipBundles().manifest(path))) + 1
+
+
 def test_a_cancel_between_entries_stops_the_extraction(tmp_path):
     asked = []

diff --git a/tests/server/test_import.py b/tests/server/test_import.py
--- a/tests/server/test_import.py
+++ b/tests/server/test_import.py
@@ -195,9 +195,9 @@ class _Rig:
         return "job"

     # Bundles
-    def extract(self, path, manifest, data, materials, stop):
+    def extract(self, path, manifest, data, materials, stop, progress):
         self._step("extract")
-        self.zip.extract(path, manifest, data, materials, stop)
+        self.zip.extract(path, manifest, data, materials, stop, progress)


 class _Citations:
@@ -240,6 +240,7 @@ async def _run(rig: _Rig, path: Path, subject="apd", replace=False, cancel=None,
             replace,
             None if outcomes is None else record,
             cancel or asyncio.Event(),
+            lambda _done, _total: None,
         )
     )

@@ -1006,9 +1007,9 @@ async def test_a_cancel_stops_a_running_extraction_between_entries(tmp_path):
     cancel = asyncio.Event()
     written: list[Path] = []

-    def extract(path, manifest, data, materials, stop):
+    def extract(path, manifest, data, materials, stop, progress):
         cancel.set()  # arrives while the thread is at work
-        rig.zip.extract(path, manifest, data, materials, stop)
+        rig.zip.extract(path, manifest, data, materials, stop, progress)
         written.extend(p for p in (*data.rglob("*"), *materials.rglob("*")) if p.is_file())

     rig.extract = extract  # pyrefly: ignore
@@ -1020,7 +1021,7 @@ async def test_a_stopping_core_stops_a_running_extraction(tmp_path):
     rig = _Rig(tmp_path)
     started, stopped = threading.Event(), []

-    def extract(path, manifest, data, materials, stop):
+    def extract(path, manifest, data, materials, stop, progress):
         started.set()
         deadline = time.monotonic() + 3
         while not stop() and time.monotonic() < deadline:
@@ -1051,7 +1052,9 @@ async def test_a_map_whose_index_lists_no_file_is_active(tmp_path):
     parts = ("index", "map", "questions")
     path = sound_bundle(tmp_path, parts=parts, files=(), passages=0, representation="by-line")
     job = RunImportJobHandler(rig, real_map, rig, rig, _Bundles(rig), rig)
-    await job.handle(RunImportJob("apd", str(path), False, None, asyncio.Event()))
+    await job.handle(
+        RunImportJob("apd", str(path), False, None, asyncio.Event(), lambda _done, _total: None)
+    )
     assert _indexes(rig) == [("by-line", "Rig's own", 1)]


diff --git a/tests/server/test_job_runner.py b/tests/server/test_job_runner.py
--- a/tests/server/test_job_runner.py
+++ b/tests/server/test_job_runner.py
@@ -31,7 +31,7 @@ from groundly_server.modules.jobs import (
     RetryRefused,
     StaleCopyRetry,
 )
-from groundly_server.modules.jobs.application import JobRunner
+from groundly_server.modules.jobs.application import GetJobHandler, JobRunner, ListJobsHandler
 from groundly_server.modules.subjects import (
     CopyFromElsewhere,
     CourseIndex,
@@ -90,8 +90,9 @@ class ScriptedImporter:
         self.calls: list[tuple] = []
         self.entered = asyncio.Event()

-    async def run(self, subject, path, replace, on_outcomes, cancel) -> bool:
+    async def run(self, subject, path, replace, on_outcomes, cancel, on_progress) -> bool:
         self.calls.append((subject, path, replace))
+        self.on_progress = on_progress
         self.entered.set()
         return False if self.step is None else await self.step(cancel)

@@ -696,6 +697,38 @@ async def test_an_import_job_runs_through_the_importer_with_its_path_and_replace
     await runner.shutdown()


+@pytest.mark.parametrize("end", ["succeeded", "failed", "cancelled", "interrupted"])
+async def test_the_progress_of_an_import_is_shown_until_it_ends(end):
+    gate = asyncio.Event()
+
+    async def step(cancel):
+        importer.on_progress(3, 10)
+        await gate.wait()
+        if end == "failed":
+            raise JobFailed("broken")
+        return cancel.is_set()
+
+    importer = ScriptedImporter(step)
+    runner, store, _ = await make(importer=importer)
+    job = await runner.enqueue_import("os", "/b/os.zip", False)
+    await asyncio.wait_for(importer.entered.wait(), 5)
+    assert runner.progress() == {job.id: (3, 10)}
+    for listed in (
+        (await GetJobHandler(store, runner).handle(GetJob(job.id)))[0],
+        *await ListJobsHandler(store, runner).handle(ListJobs()),
+    ):
+        assert listed.job.progress == (3, 10)
+    if end == "cancelled":
+        assert (await runner.cancel(job.id)).progress == (3, 10)
+    if end == "interrupted":
+        await runner.shutdown()
+    gate.set()
+    await finished(store, job.id)
+    ended, _ = await GetJobHandler(store, runner).handle(GetJob(job.id))
+    assert (ended.job.state, ended.job.progress) == (end, None)
+    await runner.shutdown()
+
+
 async def test_an_import_on_a_runner_without_an_importer_fails():
     runner, store, _ = await make()
     job = await runner.enqueue_import("os", "/b/os.zip", False)
diff --git a/tests/server/test_jobs_store.py b/tests/server/test_jobs_store.py
--- a/tests/server/test_jobs_store.py
+++ b/tests/server/test_jobs_store.py
@@ -40,6 +40,17 @@ async def test_store_round_trip_and_unfinished(tmp_path):
     assert await store.items(b.id) == []


+async def test_progress_is_never_stored(tmp_path):
+    store = SqlJobStore(tmp_path / "jobs.db")
+    job = await store.add(Job("import", "os", None, created_at="t"))
+    job.start("t")
+    job.progress = (3, 10)
+    await store.save(job)
+    assert (await store.get(job.id)).progress is None
+    with sqlite3.connect(tmp_path / "jobs.db") as c:
+        assert "progress" not in {r[1] for r in c.execute("PRAGMA table_info(jobs)")}
+
+
 async def test_a_newer_schema_is_refused(tmp_path):
     path = tmp_path / "jobs.db"
     await SqlJobStore(path).recent()
diff --git a/tests/server/test_run_lane.py b/tests/server/test_run_lane.py
--- a/tests/server/test_run_lane.py
+++ b/tests/server/test_run_lane.py
@@ -140,7 +140,7 @@ class FakeImports:
     def __init__(self) -> None:
         self.entered, self.release = asyncio.Event(), asyncio.Event()

-    async def run(self, subject, path, replace, on_outcomes, cancel) -> bool:
+    async def run(self, subject, path, replace, on_outcomes, cancel, on_progress) -> bool:
         self.entered.set()
         await self.release.wait()
         return False
```

- [ ] **Step 2: Watch them fail.**

```sh
uv run --locked pytest -q --continue-on-collection-errors tests/server/test_bundle_reader.py tests/server/test_jobs_store.py tests/server/test_job_runner.py tests/integration/test_import_http.py -k 'progress or how_far or cancel_between_entries'
```

Expected: 8 failed, because `extract` and the job know no progress. Run only these: without the new argument, some tests of `test_import.py` wait for a build that never starts.

- [ ] **Step 3: Write the code.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=5 -v n=2 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/apps/server/src/groundly_server/container.py b/apps/server/src/groundly_server/container.py
--- a/apps/server/src/groundly_server/container.py
+++ b/apps/server/src/groundly_server/container.py
@@ -489,12 +489,13 @@ class DispatchingImporter:
         replace: bool,
         on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None,
         cancel: asyncio.Event,
+        on_progress: Callable[[int, int], None],
     ) -> bool:
         try:
             async with self._container() as scope:
                 mediator = await scope.get(Mediator)
                 return await mediator.send(
-                    RunImportJob(subject, path, replace, on_outcomes, cancel)
+                    RunImportJob(subject, path, replace, on_outcomes, cancel, on_progress)
                 )
         except _IMPORT_CAUSES as error:
             raise JobFailed(str(error)) from None
diff --git a/apps/server/src/groundly_server/hosts/api.py b/apps/server/src/groundly_server/hosts/api.py
--- a/apps/server/src/groundly_server/hosts/api.py
+++ b/apps/server/src/groundly_server/hosts/api.py
@@ -365,6 +365,8 @@ def _job_data(job: Job, **detail: object) -> dict[str, object]:
     data: dict[str, object] = {**asdict(job)}
     data["index"] = index_of(job) if job.kind == "index" else None
     data.pop("params")  # holds folders and bundle paths; no reply carries them
+    progress = job.progress
+    data["progress"] = progress and {"done": progress[0], "total": progress[1]}
     run = {name: data.pop(name) for name in _RUN_FIELDS}
     data["run"] = {**run, **detail} if job.kind == "run" else None
     return data
diff --git a/apps/server/src/groundly_server/modules/jobs/application.py b/apps/server/src/groundly_server/modules/jobs/application.py
--- a/apps/server/src/groundly_server/modules/jobs/application.py
+++ b/apps/server/src/groundly_server/modules/jobs/application.py
@@ -473,6 +473,11 @@ class JobRunner:
         """What each working run has written so far, by job id."""
         return {job_id: self._so_far(run)[0] for job_id, run in self._working.items()}

+    def progress(self) -> dict[int, tuple[int, int]]:
+        """How far the working index or import job is, by job id."""
+        job = self._current
+        return {} if job is None or not job.id or job.progress is None else {job.id: job.progress}
+
     def _so_far(self, run: _Run) -> tuple[dict[str, int], str]:
         """What a working run has written: its outcome once the executor returned it."""
         if run.outcome is not None:
@@ -685,6 +690,9 @@ class JobRunner:
             await self._store.add_items(job_id, outcomes, self._now())
             await self._announce(job)

+        def progressed(done: int, total: int) -> None:
+            job.progress = (done, total)
+
         async def record_one(outcome: FileOutcome) -> None:
             await record([outcome])

@@ -708,7 +716,12 @@ class JobRunner:
                         if self._importer is None:
                             raise JobFailed("import is not available")
                         stopped = await self._importer.run(
-                            job.subject, params["path"], params["replace"], record, self._cancel
+                            job.subject,
+                            params["path"],
+                            params["replace"],
+                            record,
+                            self._cancel,
+                            progressed,
                         )
                     else:
                         run = await self._executor.run(
@@ -1002,16 +1015,21 @@ class RetryJobHandler:


 async def _listed(
-    store: JobStore, live: dict[int, dict[str, int]], jobs: list[Job]
+    store: JobStore,
+    live: dict[int, dict[str, int]],
+    progress: dict[int, tuple[int, int]],
+    jobs: list[Job],
 ) -> list[ListedJob]:
-    """`live` must have been taken before `jobs` were read: a run that ended in between then
-    shows its stored counts, never none."""
+    """`live` and `progress` must have been taken before `jobs` were read: a run that ended in
+    between then shows its stored counts, never none, and an ended job no progress."""
     files = await store.file_counts([j.id for j in jobs if j.kind == "index" and j.id])
     listed = []
     for job in jobs:
         assert job.id is not None
         if job.state in _ACTIVE and job.id in live:
             job = replace(job, gate_writes=live[job.id])
+        if job.state in _ACTIVE and job.id in progress:
+            job = replace(job, progress=progress[job.id])
         counts = files.get(job.id or 0, (0, 0)) if job.kind == "index" else None
         listed.append(ListedJob(job, counts))
     return listed
@@ -1023,8 +1041,8 @@ class ListJobsHandler:
         self._runner = runner

     async def handle(self, q: ListJobs) -> list[ListedJob]:
-        live = self._runner.live_counts()
-        return await _listed(self._store, live, await self._store.listed(q.limit))
+        live, progress = self._runner.live_counts(), self._runner.progress()
+        return await _listed(self._store, live, progress, await self._store.listed(q.limit))


 class GetJobHandler:
@@ -1033,9 +1051,9 @@ class GetJobHandler:
         self._runner = runner

     async def handle(self, q: GetJob) -> tuple[ListedJob, list[FileOutcome]]:
-        live = self._runner.live_counts()
+        live, progress = self._runner.live_counts(), self._runner.progress()
         job = await self._store.get(q.job_id)
         if job is None:
             raise JobNotFound(q.job_id)
-        (listed,) = await _listed(self._store, live, [job])
+        (listed,) = await _listed(self._store, live, progress, [job])
         return listed, await self._store.items(q.job_id)
diff --git a/apps/server/src/groundly_server/modules/jobs/domain.py b/apps/server/src/groundly_server/modules/jobs/domain.py
--- a/apps/server/src/groundly_server/modules/jobs/domain.py
+++ b/apps/server/src/groundly_server/modules/jobs/domain.py
@@ -133,6 +133,8 @@ class Job:
     # Assign a new dict, never mutate: a retry shares it.
     params: dict[str, Any] | None = None
     id: int | None = None
+    # Bytes done and in all while a job works, None while that isn't known. Never stored.
+    progress: tuple[int, int] | None = None

     def _require(self, action: str, *allowed: str) -> None:
         if self.state not in allowed:
@@ -162,13 +164,14 @@ class Job:
     ) -> None:
         self._require("finish", "running", "cancelling")
         self.state = "cancelled" if stopped_on_cancel else "succeeded"
-        self.finished_at = now
+        self.finished_at, self.progress = now, None
         self.unavailable_sources = unavailable_sources
         self.cache_warnings = list(cache_warnings) if cache_warnings else None

     def fail(self, now: str, error: str) -> None:
         self._require("fail", "running", "cancelling")
         self.state, self.finished_at, self.error = "failed", now, error
+        self.progress = None

     def finish_run(self, now: str, outcome: RunOutcome) -> None:
         self._require("finish", "running", "cancelling")
@@ -183,6 +186,7 @@ class Job:
         self._require("be interrupted", "queued", "running", "cancelling")
         self._never_started()
         self.state, self.finished_at, self.reason = "interrupted", now, reason
+        self.progress = None


 def index_of(job: Job) -> str:
diff --git a/apps/server/src/groundly_server/modules/jobs/ports.py b/apps/server/src/groundly_server/modules/jobs/ports.py
--- a/apps/server/src/groundly_server/modules/jobs/ports.py
+++ b/apps/server/src/groundly_server/modules/jobs/ports.py
@@ -81,8 +81,10 @@ class ImportExecutor(Protocol):
         replace: bool,
         on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None,
         cancel: asyncio.Event,
+        on_progress: Callable[[int, int], None],
     ) -> bool:
-        """True when it stopped on the cancel. Raises JobFailed with the cause."""
+        """True when it stopped on the cancel. Raises JobFailed with the cause. `on_progress`
+        takes the bytes extracted and in all, and is called from another thread."""
         ...


diff --git a/apps/server/src/groundly_server/modules/sharing/adapters.py b/apps/server/src/groundly_server/modules/sharing/adapters.py
--- a/apps/server/src/groundly_server/modules/sharing/adapters.py
+++ b/apps/server/src/groundly_server/modules/sharing/adapters.py
@@ -182,7 +182,12 @@ def _new_file(base: Path, name: str) -> tuple[Path, BinaryIO]:


 def _save(
-    bundle: zipfile.ZipFile, info: zipfile.ZipInfo, base: Path, name: str, listed: tuple[str, int]
+    bundle: zipfile.ZipFile,
+    info: zipfile.ZipInfo,
+    base: Path,
+    name: str,
+    listed: tuple[str, int],
+    written: Callable[[int], None],
 ) -> None:
     expected, size = listed
     path, out = _new_file(base, name)
@@ -197,6 +202,7 @@ def _save(
                     break
                 digest.update(chunk)
                 out.write(chunk)
+                written(read)
         if (read, digest.hexdigest()) != (size, expected):
             raise InvalidBundle(f"entry {quoted(info.orig_filename)} has the wrong size or digest")
         saved = True
@@ -263,11 +269,13 @@ class ZipBundles:
         data: Path,
         materials: Path,
         stop: Callable[[], bool],
+        progress: Callable[[int, int], None],
     ) -> None:
         """Extract every entry the manifest lists: the data entries under `data`, the files as
         `<source>/<relative path>` under `materials`. Returns early once `stop` says so.
         Blocking."""
         expected = expected_entries(manifest)
+        total = sum(size for _, size in expected.values())
         where = {name: (data, name) for name in expected}
         if "materials" in manifest.parts:
             where |= {
@@ -277,16 +285,24 @@ class ZipBundles:
         with _opened(path) as bundle:
             found = _directory(bundle, expected)
             data.mkdir(parents=True, exist_ok=True)
-            if (
-                sum(size for _, size in expected.values()) + SPARE_BYTES
-                > shutil.disk_usage(data).free
-            ):
+            if total + SPARE_BYTES > shutil.disk_usage(data).free:
                 raise InvalidBundle("there is not enough free space for what the bundle holds")
+            done = 0
+            progress(done, total)
             for name, listed in expected.items():
                 if stop():
                     return
                 base, relative = where[name]
-                _save(bundle, found[name], base, relative, listed)
+                before = done
+                _save(
+                    bundle,
+                    found[name],
+                    base,
+                    relative,
+                    listed,
+                    lambda read, before=before: progress(before + read, total),
+                )
+                done += listed[1]

     def write(
         self,
diff --git a/apps/server/src/groundly_server/modules/sharing/application.py b/apps/server/src/groundly_server/modules/sharing/application.py
--- a/apps/server/src/groundly_server/modules/sharing/application.py
+++ b/apps/server/src/groundly_server/modules/sharing/application.py
@@ -327,6 +327,7 @@ class RunImportJob(Command[bool]):
     replace: bool
     on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None
     cancel: asyncio.Event
+    on_progress: Callable[[int, int], None]  # bytes extracted and in all, from another thread


 def _target(manifest: BundleManifest, name: str | None) -> str:
@@ -534,6 +535,7 @@ class RunImportJobHandler:
                 data,
                 materials,
                 lambda: stopping.is_set() or cmd.cancel.is_set(),
+                cmd.on_progress,
             )
         )
         try:
diff --git a/apps/server/src/groundly_server/modules/sharing/ports.py b/apps/server/src/groundly_server/modules/sharing/ports.py
--- a/apps/server/src/groundly_server/modules/sharing/ports.py
+++ b/apps/server/src/groundly_server/modules/sharing/ports.py
@@ -109,9 +109,11 @@ class Bundles(Protocol):
         data: Path,
         materials: Path,
         stop: Callable[[], bool],
+        progress: Callable[[int, int], None],
     ) -> None:
         """Check the zip against the manifest, then extract its data entries under `data` and
-        its files under `materials`, until `stop` says so. Blocking."""
+        its files under `materials`, until `stop` says so. `progress` takes the bytes written
+        and in all, and never falls. Blocking."""
         ...

     def write(
diff --git a/packages/contracts/src/groundly_contracts/api.py b/packages/contracts/src/groundly_contracts/api.py
--- a/packages/contracts/src/groundly_contracts/api.py
+++ b/packages/contracts/src/groundly_contracts/api.py
@@ -137,6 +137,13 @@ class FileCounts(_Strict):
     failed: int


+class JobProgress(_Strict):
+    """Bytes done and in all."""
+
+    done: int
+    total: int
+
+
 class JobInfo(_Strict):
     """`sources` None means every source of the subject. `linked` names the source the index
     request created, on that request's answer only."""
@@ -161,6 +168,11 @@ class JobInfo(_Strict):
     index: str | None = None  # the index an index job works on; None for an import or a run
     run: RunInfo | None = None
     files: FileCounts | None = None  # index jobs, in the list and the detail
+    progress: JobProgress | None = Field(
+        default=None,
+        description="How far a working import is with its files; null while that isn't known "
+        "and once the job has ended.",
+    )


 class JobDetail(JobInfo):
```

- [ ] **Step 4: Regenerate the API document and its types.** Only `openapi.json` and `schema.d.ts` may change; the page isn't rebuilt.

```sh
uv run --locked python -m tooling.export_openapi
(cd apps/ui && pnpm install --frozen-lockfile && pnpm run gen:api && pnpm run check)
```

Expected: 0 errors from `svelte-check`.

- [ ] **Step 5: Run the tests and the checks.** The test lines don't depend on each other and may run at the same time.

```sh
uv run --locked pytest -q tests/server/test_bundle_reader.py tests/server/test_import.py tests/server/test_jobs_store.py tests/server/test_job_runner.py tests/server/test_run_lane.py
uv run --locked pytest -q tests/integration/test_import_http.py
uv run --locked pytest -q tests/architecture/test_openapi_drift.py tests/architecture/test_import_contracts.py tests/architecture/test_module_api.py
uv run --locked --all-packages ruff check src apps packages services tests
uv run --locked ruff format --check apps/server/src/groundly_server/container.py apps/server/src/groundly_server/hosts/api.py apps/server/src/groundly_server/modules/jobs/application.py apps/server/src/groundly_server/modules/jobs/domain.py apps/server/src/groundly_server/modules/jobs/ports.py apps/server/src/groundly_server/modules/sharing/adapters.py apps/server/src/groundly_server/modules/sharing/application.py apps/server/src/groundly_server/modules/sharing/ports.py packages/contracts/src/groundly_contracts/api.py tests/integration/test_import_http.py tests/server/test_bundle_reader.py tests/server/test_import.py tests/server/test_job_runner.py tests/server/test_jobs_store.py tests/server/test_run_lane.py
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages lint-imports --no-cache
```

Expected: all pass.

- [ ] **Step 6: Commit.** Stage the files named above.

```sh
git commit -m "feat: say how far a working import is"
```

### Task 6: Show it in the terminal

Items 6 and 47 (the client and the parity rows of `groundly export` and `groundly import`).

**Files:**
- Modify: `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`, `docs/v2/parity.md`
- Test: `tests/client/test_client.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Consumes: `JobInfo.progress` from Task 5, and the `content-length` that the export route already sends.
- Produces: `Client.export(subject, to, parts=None, replace=False, on_progress: Callable[[int, int], None] | None = None)`, called with the bytes received and in all, and never when the total is unknown.

Each transfer prints at most one line per tenth, so the output stays short in a log too. An import that is over before the first poll prints none.

- [ ] **Step 1: Write the tests.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=6 -v n=1 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/tests/cli/test_cli.py b/tests/cli/test_cli.py
--- a/tests/cli/test_cli.py
+++ b/tests/cli/test_cli.py
@@ -1612,8 +1612,10 @@ class FakeExporter:
             failed=self.counts[1],
         )

-    def export(self, subject, to, parts=None, replace=False):
+    def export(self, subject, to, parts=None, replace=False, on_progress=None):
         self.calls.append((subject, to, parts, replace))
+        for done in (1_000_000, 1_500_000, 1_900_000, 10_000_000):
+            on_progress(done, 10_000_000)
         to.write_bytes(b"new")


@@ -1636,6 +1638,17 @@ def test_export_prints_what_the_bundle_holds_and_writes_it_here(exporter):
     assert exporter.calls == [("apd", Path("apd.groundly"), "materials", False)]


+def test_export_says_it_is_preparing_and_then_how_much_has_arrived(exporter):
+    r = CliRunner().invoke(app, ["export", "apd"])
+    assert r.exit_code == 0, r.output
+    assert r.output.splitlines()[-4:] == [
+        "preparing the bundle",
+        "received 10% of 10.0 MB",
+        "received 100% of 10.0 MB",
+        "wrote apd.groundly",
+    ]
+
+
 def test_an_existing_file_is_replaced_only_after_a_yes(exporter, tmp_path):
     target = tmp_path / "apd.groundly"
     target.write_bytes(b"old")
@@ -1720,6 +1733,21 @@ def test_import_prints_what_the_bundle_holds_and_follows_the_job(importer, tmp_p
     assert "groundly index" not in r.output


+def test_import_shows_how_much_is_unpacked(importer):
+    def at(done):
+        return _job(state="running", items=[], progress={"done": done, "total": 2_000_000})
+
+    importer.script += [_job(state="running", items=[]), at(0), at(500_000), at(500_001)]
+    importer.script += [at(2_000_000), _job(state="succeeded", items=[A])]
+    r = CliRunner().invoke(app, ["import", "apd.groundly"])
+    assert r.exit_code == 0, r.output
+    assert [line for line in r.output.splitlines() if line.startswith("unpacked")] == [
+        "unpacked 0% of 2.0 MB",
+        "unpacked 20% of 2.0 MB",
+        "unpacked 100% of 2.0 MB",
+    ]
+
+
 def test_a_materials_only_import_ends_by_naming_the_index_command(importer):
     importer.found = {"parts": ["materials"]}
     importer.script += [_job(state="succeeded", items=[A])]
diff --git a/tests/client/test_client.py b/tests/client/test_client.py
--- a/tests/client/test_client.py
+++ b/tests/client/test_client.py
@@ -483,6 +483,22 @@ def test_an_export_whose_last_move_fails_deletes_only_its_own_file(tmp_path, mon
     assert [p.read_bytes() for p in tmp_path.iterdir()] == [b"theirs"]


+@pytest.mark.parametrize("sized", [True, False])
+def test_export_tells_how_much_has_arrived_when_the_whole_is_known(tmp_path, sized):
+    chunks, seen = [b"abc", b"de"], []
+    headers = {"content-length": "5"} if sized else {}
+    client = Client(
+        "http://127.0.0.1:1",
+        transport=httpx.MockTransport(
+            lambda _: httpx.Response(200, headers=headers, content=iter(chunks))
+        ),
+    )
+    target = tmp_path / "apd.groundly"
+    client.export("apd", target, on_progress=lambda *step: seen.append(step))
+    assert target.read_bytes() == b"abcde"
+    assert seen == ([(3, 5), (5, 5)] if sized else [])
+
+
 def test_export_info_asks_for_the_parts_without_a_timeout():
     seen: list[httpx.Request] = []

```

- [ ] **Step 2: Watch them fail.**

```sh
uv run --locked pytest -q --continue-on-collection-errors tests/cli/test_cli.py tests/client/test_client.py
```

Expected: 9 failed: `export` takes no `on_progress`, and nothing prints `preparing the bundle` or `unpacked`.

- [ ] **Step 3: Write the code.** This applies the diff below; if a hunk doesn't fit, make its change by hand.

```sh
awk -v t=6 -v n=2 '/^### Task /{on=($3==t":");k=0} on&&/^```diff$/{k++;p=(k==n);next} /^```$/{p=0} p' docs/superpowers/plans/2026-12-30-bundle-fixes.md | git apply --recount
```

```diff
diff --git a/apps/cli/src/groundly_cli/app.py b/apps/cli/src/groundly_cli/app.py
--- a/apps/cli/src/groundly_cli/app.py
+++ b/apps/cli/src/groundly_cli/app.py
@@ -8,6 +8,7 @@ import threading
 import time
 import unicodedata
 from collections import Counter
+from collections.abc import Callable
 from pathlib import Path
 from typing import Annotated, Any

@@ -262,13 +263,28 @@ def _after_reading(client: Client, job: JobInfo) -> list[str]:
     return lines


+def _steps(verb: str) -> Callable[[int, int], None]:
+    """Prints how far a transfer is, once for every tenth."""
+    shown = -1
+
+    def show(done: int, total: int) -> None:
+        nonlocal shown
+        if total and (tenth := done * 10 // total) > shown:
+            shown = tenth
+            _echo(f"{verb} {tenth * 10}% of {_format_bytes(total)}")
+
+    return show
+
+
 def _follow(client: Client, job_id: int, verbose: bool) -> None:
     """Print each file as the job records it, then its summary and final state. Exits 0 only
     for a job that succeeded with no failed file; Ctrl-C leaves the job running."""
-    seen = 0
+    seen, unpacked = 0, _steps("unpacked")
     try:
         while True:
             job = client.job(job_id)
+            if job.progress is not None:
+                unpacked(job.progress.done, job.progress.total)
             for f in job.items[seen:]:
                 _print_outcome(f, verbose)
             seen = len(job.items)
@@ -636,7 +652,8 @@ def export(
         if not yes and os.path.lexists(target):
             typer.confirm(_inert(f"Replace {target}?"), abort=True)
             replace = True
-        client.export(subject, target, parts, replace)
+        _echo("preparing the bundle")
+        client.export(subject, target, parts, replace, on_progress=_steps("received"))
     except GroundlyError as exc:
         raise _fail(str(exc)) from exc
     _echo(f"wrote {target}")
diff --git a/docs/v2/parity.md b/docs/v2/parity.md
--- a/docs/v2/parity.md
+++ b/docs/v2/parity.md
@@ -31,8 +31,8 @@ Every v1 capability at `d4cc0fb`, the v2 phase that ports, redesigns or retires
 | `groundly models uninstall` | cli | groundly/cli/models.py | 4 | redesigned | Phase 4: removes Groundly's own models only; refused while RAG is working | `tests/cli/test_cli.py::test_uninstall_asks_and_minus_y_does_not`, `tests/integration/test_models.py::test_install_then_list_then_uninstall`, `tests/rag/test_app.py::test_uninstall_is_refused_by_name_while_rag_works`, `tests/rag/test_store.py::test_uninstall_deletes_everything_under_models_and_nothing_else` |
 | `groundly skill install` | cli | groundly/cli/skill.py | 6 | redesigned | 6a spec: installs the mapping skill only; the question and grade skills arrive with their phases; 6b spec: installs the question-writing skill too, asks before replacing a v1 copy and says what to tell the agent; 7 spec: installs `groundly-grade` too (a v1 copy is replaced only after a yes) and names `grade my test` | `tests/cli/test_skill.py::test_a_planted_file_link_is_refused_and_never_followed`, `tests/cli/test_skill.py::test_install_copies_all_skills_and_says_how_to_connect`, `tests/cli/test_skill.py::test_a_v1_questions_copy_is_out_of_date_and_a_no_keeps_it_byte_for_byte`, `tests/cli/test_skill.py::test_the_questions_skill_text_teaches_the_whole_flow`, `tests/cli/test_skill.py::test_a_v1_grade_copy_is_replaced_only_after_yes_and_uninstall_removes_it`, `tests/cli/test_skill.py::test_the_grade_skill_text_teaches_the_whole_flow` |
 | `groundly skill uninstall` | cli | groundly/cli/skill.py | 6 | redesigned | 6a spec: removes the mapping skill and its empty folder; 6b spec: removes both skills; 7 spec: removes `groundly-grade` too, also a v1 copy | `tests/cli/test_skill.py::test_uninstall_removes_the_skill_and_its_empty_folder`, `tests/cli/test_skill.py::test_uninstall_asks_once_and_a_no_removes_nothing`, `tests/cli/test_skill.py::test_a_v1_grade_copy_is_replaced_only_after_yes_and_uninstall_removes_it` |
-| `groundly export` | cli | groundly/cli/sharing.py, groundly/core/bundle.py | 9 | redesigned | group 5; 9a spec: the bundle is data files in parts that keep the source folder tree, never a database; `--parts` (materials, index, map, questions) replaces `--no-materials`, `--to` replaces `--out`; export never writes test history; `safe-files` spec: a file that appears meanwhile is left alone | `tests/cli/test_cli.py::test_export_prints_what_the_bundle_holds_and_writes_it_here`, `tests/cli/test_cli.py::test_to_a_folder_writes_the_bundle_inside_it`, `tests/cli/test_cli.py::test_a_refused_export_writes_nothing_and_says_why`, `tests/integration/test_export_http.py::test_export_never_reads_progress_db`, `tests/architecture/test_sharing_ownership.py::test_sharing_never_names_a_database`, `tests/integration/test_import_http.py::test_a_round_trip_keeps_search_the_map_and_the_bank_and_starts_without_history`, `tests/e2e/test_acceptance.py::test_a_subject_round_trips_through_a_bundle`, `tests/client/test_client.py::test_an_export_leaves_alone_what_appeared_meanwhile` |
-| `groundly import` | cli | groundly/cli/sharing.py, groundly/core/bundle.py | 9 | redesigned | group 5; 9a spec: v2 bundles only, a v1 bundle is refused by name; a job of kind `import` through `POST /api/import/info` and `POST /api/import`; an existing name needs `--as` or `--replace`; a bundle from another embedding pin is refused, not re-embedded | `tests/cli/test_cli.py::test_import_prints_what_the_bundle_holds_and_follows_the_job`, `tests/integration/test_import_http.py::test_a_round_trip_keeps_search_the_map_and_the_bank_and_starts_without_history`, `tests/security/test_bundle_import.py::test_a_hostile_import_leaves_the_existing_subject_untouched`, `tests/security/test_bundle_import.py::test_another_pin_a_groundly_1_bundle_and_an_unknown_part_are_refused_by_name`, `tests/integration/test_import_http.py::test_an_existing_name_is_refused_and_as_imports_beside_it`, `tests/e2e/test_acceptance.py::test_a_subject_round_trips_through_a_bundle` |
+| `groundly export` | cli | groundly/cli/sharing.py, groundly/core/bundle.py | 9 | redesigned | group 5; 9a spec: the bundle is data files in parts that keep the source folder tree, never a database; `--parts` (materials, index, map, questions) replaces `--no-materials`, `--to` replaces `--out`; export never writes test history; `safe-files` spec: a file that appears meanwhile is left alone; `bundle-fixes`: it says that it is preparing, then how much has arrived | `tests/cli/test_cli.py::test_export_prints_what_the_bundle_holds_and_writes_it_here`, `tests/cli/test_cli.py::test_export_says_it_is_preparing_and_then_how_much_has_arrived`, `tests/cli/test_cli.py::test_to_a_folder_writes_the_bundle_inside_it`, `tests/cli/test_cli.py::test_a_refused_export_writes_nothing_and_says_why`, `tests/integration/test_export_http.py::test_export_never_reads_progress_db`, `tests/architecture/test_sharing_ownership.py::test_sharing_never_names_a_database`, `tests/integration/test_import_http.py::test_a_round_trip_keeps_search_the_map_and_the_bank_and_starts_without_history`, `tests/e2e/test_acceptance.py::test_a_subject_round_trips_through_a_bundle`, `tests/client/test_client.py::test_an_export_leaves_alone_what_appeared_meanwhile` |
+| `groundly import` | cli | groundly/cli/sharing.py, groundly/core/bundle.py | 9 | redesigned | group 5; 9a spec: v2 bundles only, a v1 bundle is refused by name; a job of kind `import` through `POST /api/import/info` and `POST /api/import`; an existing name needs `--as` or `--replace`; a bundle from another embedding pin is refused, not re-embedded; `bundle-fixes`: it shows how much is unpacked | `tests/cli/test_cli.py::test_import_prints_what_the_bundle_holds_and_follows_the_job`, `tests/cli/test_cli.py::test_import_shows_how_much_is_unpacked`, `tests/integration/test_import_http.py::test_a_working_import_says_how_far_it_is_and_an_ended_one_does_not`, `tests/integration/test_import_http.py::test_a_round_trip_keeps_search_the_map_and_the_bank_and_starts_without_history`, `tests/security/test_bundle_import.py::test_a_hostile_import_leaves_the_existing_subject_untouched`, `tests/security/test_bundle_import.py::test_another_pin_a_groundly_1_bundle_and_an_unknown_part_are_refused_by_name`, `tests/integration/test_import_http.py::test_an_existing_name_is_refused_and_as_imports_beside_it`, `tests/e2e/test_acceptance.py::test_a_subject_round_trips_through_a_bundle` |
 | `groundly backup` | cli | groundly/cli/backup.py, groundly/core/backup.py | 9 | pending | `backup-restore` | |
 | `groundly restore` | cli | groundly/cli/backup.py, groundly/core/restore.py | 9 | pending | `backup-restore`; reads a folder only, not the zips of a drive's website | |
 | `groundly config` | cli | groundly/cli/models.py | 9 | pending | `backup-hourly-page` | |
diff --git a/packages/client/src/groundly_client/__init__.py b/packages/client/src/groundly_client/__init__.py
--- a/packages/client/src/groundly_client/__init__.py
+++ b/packages/client/src/groundly_client/__init__.py
@@ -1,6 +1,7 @@
 """Typed Python client for Core's HTTP API, found through start.json."""

 import os
+from collections.abc import Callable
 from contextlib import suppress
 from pathlib import Path
 from typing import TypeVar
@@ -220,10 +221,16 @@ class Client:
         return self._call(ExportInfo, "GET", path, params=params, timeout=None)

     def export(
-        self, subject: str, to: Path, parts: str | None = None, replace: bool = False
+        self,
+        subject: str,
+        to: Path,
+        parts: str | None = None,
+        replace: bool = False,
+        on_progress: Callable[[int, int], None] | None = None,
     ) -> None:
         """Write the subject's bundle to `to`, which gets it only once it is complete. Without
-        `replace`, whatever is at `to` by then is left alone."""
+        `replace`, whatever is at `to` by then is left alone. `on_progress` takes the bytes
+        received and in all, once Core has prepared the bundle."""
         if self._http is None:
             raise NotRunning()
         params = None if parts is None else {"parts": parts}
@@ -234,10 +241,14 @@ class Client:
                 if r.status_code != 200:
                     r.read()
                     raise _refusal(r)
+                total, received = int(r.headers.get("content-length", 0)), 0
                 try:
                     with temporary.open("xb") as out:
                         for chunk in r.iter_bytes():
                             out.write(chunk)
+                            received += len(chunk)
+                            if on_progress is not None and total:
+                                on_progress(received, total)
                 except httpx.TransportError as exc:
                     raise GroundlyError("the export was cut off — try again") from exc
             if replace:
```

- [ ] **Step 4: Run the tests and the checks.** The test lines don't depend on each other and may run at the same time.

```sh
uv run --locked pytest -q tests/cli/test_cli.py tests/client/test_client.py
uv run --locked pytest -q tests/architecture/test_parity_matrix.py
uv run --locked --all-packages ruff check src apps packages services tests
uv run --locked ruff format --check apps/cli/src/groundly_cli/app.py packages/client/src/groundly_client/__init__.py tests/cli/test_cli.py tests/client/test_client.py
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages lint-imports --no-cache
```

Expected: all pass.

- [ ] **Step 5: Commit.** Stage the files named above.

```sh
git commit -m "feat: show how far an export and an import are"
```

### Task 7: Check it for real

Items 1, 2, 5 and 6 on a running Core. **Files:** none. A fault found here is fixed, with a test, in the files of the task that owns it.

**Every command below must reach only the Core this task starts.** Shell variables don't last from one call to the next, and without them `groundly` acts on `~/.groundly` and the student's own server. So each block starts by reading `env.sh`, and stops if it can't. Write the absolute path of the scratch folder wherever `<W>` stands, and run each block from the repository root.

- [ ] **Step 1: Prepare.** Make a scratch folder outside the repository, `<W>`. Save the two scripts below in it, and this as `<W>/env.sh`:

```sh
export W="<W>"
export GROUNDLY_HOME="$W/home" GROUNDLY_PORT=18931
```

Then:

```sh
. "<W>/env.sh" || exit 1
mkdir -p "$GROUNDLY_HOME" && cp -R ~/.cache/groundly-tests/models "$GROUNDLY_HOME/models"
PYTHONPATH=. uv run --locked python "$W/make.py" "$W"
uv run --locked groundly start
uv run --locked groundly index big "$W/course"
```

If the port is taken, choose another in `env.sh`. If the cached models are missing, run `uv run --locked groundly models install` with this home instead. Expected: 4 files indexed. `make.py` writes a course of four PDFs of 60 MB, and `many.groundly`, a bundle of 20,000 files whose last file has a wrong digest:

```python
import hashlib
import os
import sys
from pathlib import Path

from groundly_server.modules.sharing import BundleFile, BundleManifest

from tests.server.bundles import SOURCE, write_bundle

out = Path(sys.argv[1])
(out / "course").mkdir()
pdf = Path("tests/fixtures/corpus/Lectures/01-processes.pdf").read_bytes()
tail = pdf[pdf.rindex(b"startxref") :]  # so that a reader still finds the pages
for n in range(4):
    (out / f"course/big{n}.pdf").write_bytes(pdf + os.urandom(60_000_000) + tail)

contents = {f"d{n // 200}/n{n:05}.md": b"note %d" % n for n in range(20_000)}
digests = [hashlib.sha256(c).hexdigest() for c in contents.values()]
digests[-1] = "0" * 64
manifest = BundleManifest(
    subject="many",
    title=None,
    parts=("materials",),
    files=tuple(
        BundleFile(SOURCE, path, digest, len(content), None)
        for (path, content), digest in zip(contents.items(), digests, strict=True)
    ),
    entries=(),
    pin=None,
    representation=None,
    representation_kind=None,
    passages=0,
    topics=0,
    questions=0,
    written_at="2026-12-01T10:00:00+00:00",
    groundly_version="2.0.0",
)
entries = {f"materials/{SOURCE}/{path}": content for path, content in contents.items()}
write_bundle(out / "many.groundly", manifest, entries)
```

`status.py` imports a bundle and asks for the status until the job has ended:

```python
import sys
import time
from pathlib import Path

import httpx

answers = {"extracting": [], "deleting": []}
seen = []
with httpx.Client(base_url=sys.argv[1], timeout=30) as client:
    body = {"path": str(Path(sys.argv[2]).resolve())}
    job = client.post("/api/import", json=body).raise_for_status().json()
    while not job["finished_at"]:
        asked = time.perf_counter()
        client.get("/api/status").raise_for_status()
        took = round((time.perf_counter() - asked) * 1000)
        job = client.get(f"/api/jobs/{job['id']}").json()
        if progress := job["progress"]:
            seen.append(progress["done"])
            # The last file is written and refused, and the job hasn't ended: staging is deleted.
            whole = progress["done"] == progress["total"]
            answers["deleting" if whole else "extracting"].append(took)
        time.sleep(0.005)
for phase, times in answers.items():
    print(phase, len(times), "answers, slowest in ms:", sorted(times)[-3:])
print(job["state"], job["error"], "| progress at the end:", job["progress"])
print("never falls:", seen == sorted(seen))
```

- [ ] **Step 2: The info request.** Stop and start Core, so that RAG is stopped, then:

```sh
. "<W>/env.sh" || exit 1
uv run --locked groundly stop && uv run --locked groundly start
curl -s "http://127.0.0.1:$GROUNDLY_PORT/api/subjects/big/export/info"
uv run --locked groundly status
ls -A "$GROUNDLY_HOME/transfers"
```

*Look for:* 4 files and 12 passages, a size for `materials` only, `RAG stopped`, and no export folder in `transfers/`, which may not exist at all.

- [ ] **Step 3: The export.**

```sh
. "<W>/env.sh" || exit 1
time uv run --locked groundly export big --to "$W/big.groundly"
uv run --locked python -c "import sys, zipfile; print({(i.filename.split('/')[0], i.compress_type) for i in zipfile.ZipFile(sys.argv[1]).infolist()})" "$W/big.groundly"
```

*Look for:* `preparing the bundle`, then `received` lines that rise to 100%, then the `wrote` line. In the zip, `materials` has compression 0 and everything else 8. The trial took 1.4 s for 240 MB.

- [ ] **Step 4: The import.**

```sh
. "<W>/env.sh" || exit 1
uv run --locked groundly import "$W/big.groundly" --as copy
uv run --locked groundly import "$W/many.groundly"
```

*Look for:* the first succeeds with 4 files. The second shows `unpacked` lines that rise, then fails and names the entry with the wrong digest.

- [ ] **Step 5: Core answers while staging is deleted.**

```sh
. "<W>/env.sh" || exit 1
uv run --locked python "$W/status.py" "http://127.0.0.1:$GROUNDLY_PORT" "$W/many.groundly"
ls "$GROUNDLY_HOME/transfers"
```

*Look for:* the slowest answer while deleting is under 200 ms (under 20 ms in the trials), the job failed with the wrong digest, its progress is null at the end and never fell. No `import-` folder is left in `transfers/`.

- [ ] **Step 6: A cancel.** The import runs in the background of the same call, and is cancelled while it unpacks, which takes about 5 seconds:

```sh
. "<W>/env.sh" || exit 1
uv run --locked groundly import "$W/many.groundly" > "$W/cancel.log" 2>&1 &
for i in $(seq 100); do grep -q unpacked "$W/cancel.log" && break; sleep 0.1; done
uv run --locked groundly jobs cancel "$(sed -n 's/^job \([0-9]*\) queued$/\1/p' "$W/cancel.log")"
wait
cat "$W/cancel.log"
uv run --locked groundly subjects
ls "$GROUNDLY_HOME/transfers"
```

*Look for:* the job ends `cancelled`, `many` isn't among the subjects, and no `import-` folder is left.

- [ ] **Step 7: Clean up.**

```sh
. "<W>/env.sh" || exit 1
uv run --locked groundly stop
grep -rl Traceback "$GROUNDLY_HOME/logs"
```

*Look for:* no file named. Then delete `<W>`. Put the times and the slowest answers in the note. `git status` is clean.
