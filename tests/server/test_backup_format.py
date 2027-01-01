"""A backup's list: a bundle's manifest with the history part and what each file lacks."""

import copy
import dataclasses
import hashlib
import json

import pytest
from groundly_server.modules import sharing

SHA, OTHER = "a" * 64, "b" * 64
PARTS = ("materials", "index", "map", "questions", "progress")


def backup_list(indexed=True):
    parts = PARTS if indexed else tuple(p for p in PARTS if p != "index")
    entries = [
        path
        for part in parts
        for path in (*sharing.DATA_ENTRIES.get(part, ()),)
        + ((sharing.HISTORY_ENTRY,) if part == "progress" else ())
    ]
    return sharing.BackupList(
        subject="apd",
        title="Parallel algorithms",
        parts=parts,
        files=(
            sharing.BackupFile("slides", "c1.pdf", SHA, 10, 3 if indexed else None, indexed, None),
            sharing.BackupFile("slides", "c2.pdf", OTHER, 5, None, False, "unplugged"),
        ),
        entries=tuple(sharing.Entry(path, "c" * 64, 1) for path in entries),
        pin=sharing.Pin("BAAI/bge-m3", "abc123", 1024) if indexed else None,
        representation="default",
        representation_kind="classic-rag" if indexed else None,
        passages=4 if indexed else 0,
        topics=2,
        questions=1,
        written_at="2027-01-01T10:00:00+00:00",
        groundly_version="2.0.0",
        tests=7,
    )


@pytest.mark.parametrize("indexed", [True, False])
def test_a_list_is_read_back_as_written(indexed):
    listed = backup_list(indexed)
    raw = sharing.manifest_bytes(listed)
    assert sharing.read_list(raw) == listed
    assert sharing.list_digest(raw) == hashlib.sha256(raw).hexdigest()
    assert (sharing.BACKUP_FORMAT, sharing.MARKER) == (1, "groundly-backup.json")


def _part(name):
    return lambda d: d["parts"].remove(name)


def _set(key, value):
    return lambda d: d.__setitem__(key, value)


def _file(key, value, at=0):
    return lambda d: d["files"][at].__setitem__(key, value)


def _paths(*paths):
    def change(d):
        d["files"] = [d["files"][0] | {"relative_path": p} for p in paths]

    return change


def _unindexed(d):
    d["files"][0] |= {"indexed": False, "pages": None}


def _no_index(d):
    d["parts"].remove("index")
    d["entries"] = [e for e in d["entries"] if not e["path"].startswith("index/")]
    d |= {"pin": None, "representation_kind": None}


FAULTS = {
    "unknown-key": (_set("extra", 1), "extra"),
    "unknown-file-key": (_file("mode", 1), "mode"),
    "no-tests": (lambda d: d.pop("tests"), "tests"),
    "tests-type": (_set("tests", "7"), "tests"),
    "tests-negative": (_set("tests", -1), "tests"),
    "no-indexed": (lambda d: d["files"][0].pop("indexed"), "indexed"),
    "no-missing": (lambda d: d["files"][0].pop("missing"), "missing"),
    "unknown-missing": (_file("missing", "lost"), "missing"),
    "missing-type": (_file("missing", []), "missing"),
    "indexed-type": (_file("indexed", 1), "indexed"),
    "pages-unindexed": (_file("pages", 2, at=1), "pages"),
    "index-without-file": (_unindexed, "index"),
    "file-without-index": (_no_index, "index"),
    "no-materials": (_part("materials"), "materials"),
    "no-map": (_part("map"), "map"),
    "no-questions": (_part("questions"), "questions"),
    "no-progress": (_part("progress"), "progress"),
    "unknown-part": (lambda d: d["parts"].append("notes"), "notes"),
    "part-twice": (lambda d: d["parts"].append("map"), "twice"),
    "no-history": (lambda d: d["entries"].pop(), "tests.jsonl"),
    "no-representation": (_set("representation", None), "representation"),
    "no-pin": (_set("pin", None), "pin"),
    "no-kind": (_set("representation_kind", None), "representation_kind"),
    "path-escapes": (_paths("../c1.pdf"), "starts with '.'"),
    "path-twice": (_paths("c1.pdf", "c1.pdf"), "twice"),
    "paths-case": (_paths("Curs.pdf", "curs.pdf"), "same file"),
}


@pytest.mark.parametrize(("change", "cause"), FAULTS.values(), ids=FAULTS.keys())
def test_a_faulty_list_is_refused(change, cause):
    data = json.loads(sharing.manifest_bytes(backup_list()))
    sharing.read_list(json.dumps(data).encode())  # sound before the one change
    changed = copy.deepcopy(data)
    change(changed)
    with pytest.raises(sharing.InvalidBundle, match=cause):
        sharing.read_list(json.dumps(changed).encode())


@pytest.mark.parametrize("key", ["pin", "representation_kind"])
def test_a_list_without_an_index_has_no_pin_or_kind(key):
    data = json.loads(sharing.manifest_bytes(backup_list(indexed=False)))
    data[key] = json.loads(sharing.manifest_bytes(backup_list()))[key]
    with pytest.raises(sharing.InvalidBundle, match=key):
        sharing.read_list(json.dumps(data).encode())


def test_the_stored_files_are_the_entries_and_the_files_that_travel():
    listed = backup_list()
    assert sharing.stored_files(listed) == {SHA: 10, "c" * 64: 1}


def test_one_digest_with_two_sizes_is_refused():
    listed = backup_list()
    twice = (*listed.files, sharing.BackupFile("slides", "c3.pdf", SHA, 11, None, False, None))
    with pytest.raises(sharing.InvalidBundle, match="two sizes"):
        sharing.stored_files(dataclasses.replace(listed, files=twice))
