"""A bundle comes from a stranger. Imported through HTTP, a hostile one places nothing and
touches nothing, and what a sound one says stays data: never markup, never a path."""

import dataclasses
import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from groundly_server.modules.sharing import PARTS, Entry, Pin, read_manifest

from tests.integration.test_import_http import _imported, _post
from tests.integration.test_practice_http import ORIGIN
from tests.server import bundles
from tests.server.bundles import sound_bundle, write_bundle

SCRIPT = "<script>alert(1)</script>"
IMG = "<img src=x onerror=alert(1)>"


def _manifest(path: Path):
    with zipfile.ZipFile(path) as bundle:
        return read_manifest(bundle.read("bundle.json"))


def _rewrite(
    path: Path, edit=lambda data: None, extra=None, *, redigest: bool = True, **changes
) -> Path:
    """The bundle at `path` with its data entries changed by `edit` and its manifest by
    `changes`. The manifest's sizes and digests follow the edit unless `redigest` is off, so a
    fault in the data reaches the check that names it, not the digest's."""
    manifest = _manifest(path)
    with zipfile.ZipFile(path) as bundle:
        data = {name: bundle.read(name) for name in bundle.namelist() if name != "bundle.json"}
    edit(data)
    if redigest:
        entries = tuple(
            Entry(e.path, hashlib.sha256(data[e.path]).hexdigest(), len(data[e.path]))
            for e in manifest.entries
        )
        manifest = dataclasses.replace(manifest, entries=entries)
    return write_bundle(path, dataclasses.replace(manifest, **changes), data, extra)


def _lines(data: dict[str, bytes], name: str, change) -> None:
    """`change` the list of rows of one data file."""
    rows = [json.loads(line) for line in data[name].decode().splitlines()]
    change(rows)
    data[name] = "".join(json.dumps(row) + "\n" for row in rows).encode()


def _escaping(path):
    _rewrite(path, extra=lambda bundle: bundle.writestr("../x", b"escaped"))


def _wrong_digest(path):
    def edit(data):
        data["map/topics.jsonl"] = data["map/topics.jsonl"].replace(b"About", b"Abuot")

    _rewrite(path, edit, redigest=False)


def _non_finite(path):
    def edit(data):
        data["index/vectors.f32"] = b"\x00\x00\xc0\x7f" + data["index/vectors.f32"][4:]  # NaN

    _rewrite(path, edit)


def _unlisted_passage(path):
    # A fourth passage, so the three listed ones still match the manifest's count.
    def edit(data):
        _lines(
            data,
            "index/passages.jsonl",
            lambda rows: rows.append(rows[-1] | {"relative_path": "other.pdf", "position": 0}),
        )
        data["index/vectors.f32"] += data["index/vectors.f32"][-4096:]

    _rewrite(path, edit)


def _third_level(path):
    def edit(data):
        def deepen(rows):
            rows[0]["highest_id"] = 3
            rows.append(rows[2] | {"id": 3, "parent_id": 2, "title": "Too deep"})

        _lines(data, "map/topics.jsonl", deepen)
        _lines(data, "questions/questions.jsonl", lambda rows: rows[1].update(topic_id=3))

    _rewrite(path, edit, topics=3)


def _question_on_a_parent(path):
    def edit(data):
        _lines(data, "questions/questions.jsonl", lambda rows: rows[1].update(topic_id=1))

    _rewrite(path, edit)


def _two_correct(path):
    def edit(data):
        def both(rows):
            for option in rows[1]["options"]:
                option["correct"] = True

        _lines(data, "questions/questions.jsonl", both)

    _rewrite(path, edit)


def _citation_differs(path):
    def edit(data):
        _lines(data, "questions/evidence.jsonl", lambda rows: rows[0].update(text="other words"))

    _rewrite(path, edit)


def _page_differs(path):
    def edit(data):
        _lines(data, "questions/evidence.jsonl", lambda rows: rows[0].update(page=1))

    _rewrite(path, edit)


def _moved(path, page: int) -> None:
    """The question's passage as taken from an older revision and confirmed in the listed one,
    which holds it on page 3."""
    old = "a" * 16

    def edit(data):
        def confirm(rows):
            listed = {"sha256": rows[0]["sha256"], "handle": rows[0]["handle"], "page": page}
            rows[0].update(handle=old, sha256="1" * 64, page=2, confirmation=listed)

        _lines(data, "questions/evidence.jsonl", confirm)
        _lines(data, "questions/questions.jsonl", lambda rows: rows[1].update(evidence=[old]))

    _rewrite(path, edit)


def _other_revision(path):
    pin = _manifest(path).pin
    assert pin is not None
    _rewrite(path, pin=Pin(pin.model, "0" * 40, pin.dimensions))


FAULTS = {
    "escaping entry": (_escaping, "entry '../x' is not in bundle.json"),
    "wrong digest": (_wrong_digest, "has the wrong size or digest"),
    "non-finite vector": (_non_finite, "has a non-finite vector value"),
    "unlisted file": (_unlisted_passage, "is for a file that isn't in the bundle's file list"),
    "third level": (_third_level, "a subtopic cannot have subtopics of its own"),
    "question on a parent": (_question_on_a_parent, "topic 1 is not a topic without subtopics"),
    "structural check": (_two_correct, "a single question needs exactly one correct option"),
    "citation differs": (_citation_differs, "holds a text the bundle's index doesn't have"),
    "citation on another page": (_page_differs, "doesn't have on the page it names"),
    "confirmed on another page": (lambda path: _moved(path, 2), "on the page it names"),
    "embedding revision": (_other_revision, f"at revision {'0' * 40}"),
}


def _files(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


async def _existing(client, tmp_path) -> Path:
    """The subject apd with a test history, and its folder."""
    mine = tmp_path / "mine"
    mine.mkdir()
    assert (await _imported(client, sound_bundle(mine)))["state"] == "succeeded"
    bank = (await client.get("/api/subjects/apd/test")).json()["bank"]
    made = await client.post(
        "/api/subjects/apd/attempts",
        json={"token": "t", "bank": bank, "answers": [{"question_id": 1, "selected": [0]}]},
        headers=ORIGIN,
    )
    assert made.status_code == 200, made.text
    folder = tmp_path / "home/subjects/apd"
    assert (folder / "progress.db").is_file()
    return folder


async def test_a_rewritten_bundle_without_a_fault_imports(core, tmp_path):
    _app, client = core
    path = sound_bundle(tmp_path)
    _rewrite(path, lambda data: _lines(data, "map/topics.jsonl", lambda rows: None))
    job = await _imported(client, path)
    assert job["state"] == "succeeded", job


@pytest.mark.parametrize("way", ["replace", "beside"])
@pytest.mark.parametrize("fault", FAULTS)
async def test_a_hostile_import_leaves_the_existing_subject_untouched(core, tmp_path, fault, way):
    _app, client = core
    folder = await _existing(client, tmp_path)
    path = sound_bundle(tmp_path)
    spoil, cause = FAULTS[fault]
    spoil(path)
    before = _files(folder)
    # The sound import before this one leaves only empty folders in transfers/.
    transfers = tmp_path / "home/transfers"
    left = sorted(transfers.rglob("*"))
    assert all(p.is_dir() for p in left), left

    target = {"replace": True} if way == "replace" else {"name": "other"}
    job = await _imported(client, path, **target)

    assert job["state"] == "failed" and cause in job["error"], job
    assert _files(folder) == before
    assert sorted(p.name for p in (tmp_path / "home/subjects").iterdir()) == ["apd"]
    assert sorted(transfers.rglob("*")) == left
    assert not any(p.name == "x" for p in tmp_path.rglob("*"))


async def test_a_passage_confirmed_on_the_page_it_moved_to_imports(core, tmp_path):
    _app, client = core
    path = sound_bundle(tmp_path)
    _moved(path, 3)
    job = await _imported(client, path)
    assert job["state"] == "succeeded", job


async def test_another_pin_a_groundly_1_bundle_and_an_unknown_part_are_refused_by_name(
    core, tmp_path
):
    _app, client = core

    old = tmp_path / "old.groundly"
    with zipfile.ZipFile(old, "w") as bundle:
        bundle.writestr("manifest.json", "{}")
        bundle.writestr("store.db", "")
    r = await _post(client, old)
    assert (r.status_code, r.json()["detail"]) == (
        422,
        "made by Groundly 1 — index its files again instead",
    )

    newer = sound_bundle(tmp_path)
    _rewrite(newer, parts=(*PARTS, "flashcards"))
    r = await _post(client, newer)
    assert r.status_code == 422
    assert r.json()["detail"].startswith("unknown part 'flashcards'"), r.text

    other = sound_bundle(tmp_path)
    _other_revision(other)
    job = await _imported(client, other)
    assert job["state"] == "failed"
    assert job["error"].startswith(f"built with bge-m3 at revision {'0' * 40}"), job
    assert not (tmp_path / "home/subjects/apd").exists()


async def test_markup_in_a_bundle_stays_text(core, tmp_path, monkeypatch):
    _app, client = core
    passage = f"round robin {SCRIPT} {IMG} time quantum"
    monkeypatch.setattr(bundles, "TEXTS", (passage, *bundles.TEXTS[1:]))
    path = sound_bundle(tmp_path, title=f"{SCRIPT}{IMG}")

    def edit(data):
        _lines(
            data,
            "map/topics.jsonl",
            lambda rows: rows[1].update(title=f"{SCRIPT}{IMG}", summary=f"{IMG} {SCRIPT}"),
        )
        _lines(
            data,
            "questions/questions.jsonl",
            lambda rows: rows[1].update(stem=f"{SCRIPT} {IMG}?"),
        )

    _rewrite(path, edit)
    job = await _imported(client, path)
    assert job["state"] == "succeeded", job

    async def read(url, **params):
        r = await client.get(url, params=params)
        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "application/json", url
        return r.json()

    (listed,) = (await read("/api/subjects"))["subjects"]
    assert listed["title"] == f"{SCRIPT}{IMG}"
    topic = (await read("/api/subjects/apd/tree"))["topics"][0]
    assert (topic["title"], topic["summary"]) == (f"{SCRIPT}{IMG}", f"{IMG} {SCRIPT}")
    (question,) = (await read("/api/subjects/apd/test"))["questions"]
    assert question["stem"] == f"{SCRIPT} {IMG}?"
    hits = (await read("/api/subjects/apd/search", q="round robin time quantum"))["hits"]
    assert passage in [h["text"] for h in hits]


async def test_text_from_a_bundle_never_becomes_a_path(core, tmp_path, monkeypatch):
    _app, client = core
    hostile = "../../x"
    # One import first, so that what Core itself keeps on disk is already there.
    assert (await _imported(client, sound_bundle(tmp_path), name="first"))["state"] == "succeeded"
    monkeypatch.setattr(bundles, "TEXTS", (f"{hostile} quantum", *bundles.TEXTS[1:]))
    path = sound_bundle(tmp_path, title=hostile)

    def edit(data):
        _lines(data, "map/topics.jsonl", lambda rows: rows[1].update(title=hostile))
        _lines(
            data,
            "index/passages.jsonl",
            lambda rows: [row.update(heading_path=hostile) for row in rows],
        )

    _rewrite(path, edit)
    before = set(tmp_path.rglob("*"))
    job = await _imported(client, path)
    assert job["state"] == "succeeded", job

    placed = tmp_path / "home/subjects/apd"
    strays = [
        p
        for p in set(tmp_path.rglob("*")) - before
        # SQLite's side files come and go beside the job store.
        if not p.is_relative_to(placed) and not p.name.startswith("jobs.db")
    ]
    assert strays == []
    assert not any(p.name == "x" for p in tmp_path.rglob("*"))
    assert not (tmp_path.parent / "x").exists()

    # A source is the one bundle name that does become a folder: a path there is refused.
    other = sound_bundle(tmp_path, subject="sourced")
    file = dataclasses.replace(_manifest(other).files[0], source=hostile)
    _rewrite(other, files=(file,))
    r = await _post(client, other)
    assert r.status_code == 422, r.text
    assert r.json()["detail"].startswith(f"invalid source name '{hostile}'"), r.text
    assert not (tmp_path / "home/subjects/sourced").exists()
    assert not any(p.name == "x" for p in tmp_path.rglob("*"))
