import copy
import dataclasses
import json
import unicodedata

import pytest
from groundly_server.modules import sharing
from groundly_server.modules.indexing.application import IGNORED_DIRS
from groundly_server.modules.sharing import domain
from groundly_server.modules.subjects.domain import (
    InvalidSourceName,
    InvalidSubjectName,
    SourceName,
    SubjectName,
)

SHA = "a" * 64


def manifest(parts=sharing.PARTS):
    index = "index" in parts
    return sharing.BundleManifest(
        subject="apd",
        title="Algoritmi paraleli și distribuiți",
        parts=parts,
        files=(
            sharing.BundleFile("slides", "curs/c1.pdf", SHA, 10, 3),
            sharing.BundleFile("slides", "notes.md", SHA, 0, None),
        ),
        entries=tuple(
            sharing.Entry(path, SHA, 1) for p in parts for path in sharing.DATA_ENTRIES.get(p, ())
        ),
        pin=sharing.Pin("BAAI/bge-m3", "abc123", 1024) if index else None,
        representation="default" if index else None,
        representation_kind="classic-rag" if index else None,
        passages=4,
        topics=2,
        questions=1,
        written_at="2026-12-22T10:00:00+00:00",
        groundly_version="2.0.0.dev0",
    )


def test_parts_default_to_all_and_come_back_in_order():
    assert sharing.parse_parts(None) == sharing.PARTS
    assert sharing.parse_parts("questions,map,index,materials") == sharing.PARTS
    assert sharing.parse_parts("index") == ("index",)


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("questions", "map"),
        ("map", "index"),
        ("index,notes", "notes"),
        ("", "''"),
        ("index,index", "twice"),
    ],
)
def test_a_part_without_what_it_rests_on_is_refused_by_name(text, named):
    with pytest.raises(sharing.InvalidParts, match=named):
        sharing.parse_parts(text)


@pytest.mark.parametrize("parts", [sharing.PARTS, ("materials",)])
def test_a_manifest_reads_back_equal(parts):
    m = manifest(parts)
    assert sharing.read_manifest(sharing.manifest_bytes(m)) == m
    if parts == ("materials",):
        assert (m.pin, m.representation, m.entries) == (None, None, ())


def test_a_manifest_is_written_in_utf8_with_sorted_keys():
    raw = sharing.manifest_bytes(manifest())
    assert "și".encode() in raw
    assert list(json.loads(raw)) == sorted(json.loads(raw))


def test_a_bundles_manifest_keeps_its_keys():
    d = json.loads(sharing.manifest_bytes(manifest()))
    assert set(d) == {
        "entries",
        "files",
        "format",
        "groundly_version",
        "parts",
        "passages",
        "pin",
        "questions",
        "representation",
        "representation_kind",
        "subject",
        "title",
        "topics",
        "written_at",
    }
    assert set(d["files"][0]) == {"pages", "relative_path", "sha256", "size", "source"}
    assert set(d["entries"][0]) == {"path", "sha256", "size"}
    assert set(d["pin"]) == {"dimensions", "model", "revision"}


def put(*path_and_value):
    *path, key, value = path_and_value

    def change(d):
        for step in path:
            d = d[step]
        d[key] = value

    return change


def drop(*path):
    *head, key = path

    def change(d):
        for step in head:
            d = d[step]
        del d[key]

    return change


def files(*paths):
    """Replace the file list with one entry per (source, relative_path)."""

    def change(d):
        d["files"] = [
            {"source": s, "relative_path": p, "sha256": SHA, "size": 1, "pages": None}
            for s, p in paths
        ]

    return change


def path(p):
    return files(("slides", p))


def both(*changes):
    def change(d):
        for c in changes:
            c(d)

    return change


NFC = unicodedata.normalize("NFC", "ș.pdf")
NFD = unicodedata.normalize("NFD", "ș.pdf")

DEEPEST = "/".join(["a"] * 63 + ["x.pdf"])  # 64 segments

FAULTS = {
    "path-too-deep": (path(f"a/{DEEPEST}"), "65 segments"),
    "format": (put("format", 2), "format 2"),
    "format-bool": (put("format", True), "format"),
    "format-float": (put("format", 1.0), "format"),
    "unknown-key": (put("extra", 1), "extra"),
    "missing-key": (drop("title"), "title"),
    "unknown-file-key": (put("files", 0, "mode", 1), "mode"),
    "unknown-entry-key": (put("entries", 0, "mode", 1), "mode"),
    "unknown-pin-key": (put("pin", "mode", 1), "mode"),
    "subject-type": (put("subject", 1), "subject"),
    "title-type": (put("title", 1), "title"),
    "parts-type": (put("parts", "index"), "parts"),
    "part-type": (put("parts", [["index"]]), "part"),
    "files-type": (put("files", {}), "files"),
    "file-type": (put("files", 0, "x"), "file"),
    "source-type": (put("files", 0, "source", None), "source"),
    "path-type": (put("files", 0, "relative_path", 1), "relative_path"),
    "file-sha-type": (put("files", 0, "sha256", 1), "sha256"),
    "size-type": (put("files", 0, "size", "1"), "size"),
    "size-bool": (put("files", 0, "size", True), "size"),
    "pages-type": (put("files", 0, "pages", 1.5), "pages"),
    "entries-type": (put("entries", None), "entries"),
    "entry-path-type": (put("entries", 0, "path", []), "path"),
    "entry-size-type": (put("entries", 0, "size", None), "size"),
    "pin-type": (put("pin", "bge"), "pin"),
    "dimensions-type": (put("pin", "dimensions", "1024"), "dimensions"),
    "representation-type": (put("representation", 1), "representation"),
    "kind-type": (put("representation_kind", 1), "representation_kind"),
    "passages-type": (put("passages", 1.0), "passages"),
    "topics-type": (put("topics", "2"), "topics"),
    "questions-type": (put("questions", None), "questions"),
    "written-type": (put("written_at", 1), "written_at"),
    "version-type": (put("groundly_version", 1), "groundly_version"),
    "unknown-part": (put("parts", ["materials", "notes"]), "notes"),
    "joined-part": (put("parts", ["materials", "index,map"]), "index,map"),
    "part-twice": (put("parts", ["materials", "materials"]), "twice"),
    "no-parts": (put("parts", []), "part"),
    "map-without-index": (put("parts", ["map"]), "index"),
    "subject-climbs": (put("subject", "../x"), "subject"),
    "subject-space": (put("subject", "A b"), "subject"),
    "subject-newline": (put("subject", "apd\n"), "subject"),
    "subject-long": (put("subject", "a" * 256), "255"),
    "source-bad": (files(("a.b", "x.pdf")), "source"),
    "source-long": (files(("a" * 256, "x.pdf")), "255"),
    "path-absolute": (path("/a.pdf"), "empty"),
    "path-up": (path("a/../b.pdf"), "starts with '.'"),
    "path-dot": (path("./a.pdf"), "starts with '.'"),
    "path-empty-segment": (path("a//b.pdf"), "empty"),
    "path-empty": (path(""), "empty"),
    "path-trailing": (path("a/"), "empty"),
    "path-backslash": (path("a\\b.pdf"), "backslash"),
    "path-nul": (path("a\0.pdf"), "NUL"),
    "path-hidden-file": (path("a/.env"), "starts with '.'"),
    "path-hidden-folder": (path(".git/a.pdf"), "starts with '.'"),
    "path-surrogate": (path("a\ud800.pdf"), "UTF-8"),
    "title-surrogate": (put("title", "\ud800"), "UTF-8"),
    "segment-long": (path("ș" * 128), "255"),
    "ignored-folder": (path("node_modules/a.pdf"), "node_modules"),
    "ignored-nested": (path("x/__pycache__/a.pdf"), "__pycache__"),
    "file-and-folder": (files(("slides", "a"), ("slides", "a/b")), "both a file and a folder"),
    "file-and-folder-case": (
        files(("slides", "a"), ("slides", "a-b"), ("slides", "A/b")),
        "both a file and a folder",
    ),
    "path-twice": (files(("slides", "a"), ("slides", "a")), "twice"),
    "paths-case": (files(("slides", "Curs.pdf"), ("slides", "curs.pdf")), "Curs.pdf.*curs.pdf"),
    "paths-form": (files(("slides", NFC), ("slides", NFD)), "same file"),
    "paths-across": (files(("Notes", "a.pdf"), ("notes", "a.pdf")), "Notes/a.pdf.*notes/a.pdf"),
    "sources-case": (files(("Notes", "a.pdf"), ("notes", "b.pdf")), "'Notes'.*'notes'"),
    "pages-zero": (put("files", 0, "pages", 0), "pages"),
    "pages-negative": (put("files", 0, "pages", -1), "pages"),
    "pages-huge": (put("files", 0, "pages", 1_000_001), "pages"),
    "title-empty": (put("title", ""), "title"),
    "title-long": (put("title", "x" * 201), "title"),
    "written-words": (put("written_at", "yesterday"), "written_at"),
    "written-date": (put("written_at", "2026-12-22"), "written_at"),
    "written-newline": (put("written_at", "2026-12-22\n10:00"), "written_at"),
    "written-bad-time": (put("written_at", "2026-12-22T99:00"), "written_at"),
    "version-empty": (put("groundly_version", ""), "groundly_version"),
    "version-long": (put("groundly_version", "x" * 101), "groundly_version"),
    "version-control": (put("groundly_version", "a\x1bb"), "groundly_version"),
    "model-empty": (put("pin", "model", ""), "model"),
    "model-long": (put("pin", "model", "x" * 101), "model"),
    "revision-control": (put("pin", "revision", "a\nb"), "revision"),
    "representation-empty": (put("representation", ""), "representation"),
    "representation-long": (put("representation", "x" * 101), "representation"),
    "kind-control": (put("representation_kind", "a\tb"), "representation_kind"),
    "kind-other": (put("representation_kind", "graph"), "graph"),
    "sha-short": (put("files", 0, "sha256", "a" * 63), "sha256"),
    "sha-upper": (put("files", 0, "sha256", "A" * 64), "sha256"),
    "entry-sha-bad": (put("entries", 0, "sha256", "g" * 64), "sha256"),
    "size-negative": (put("files", 0, "size", -1), "size"),
    "size-beyond-the-disk": (put("files", 0, "size", 2**63), "size"),
    "entry-size-negative": (put("entries", 0, "size", -1), "size"),
    "dimensions-negative": (put("pin", "dimensions", -1), "dimensions"),
    "index-without-pin": (put("pin", None), "pin"),
    "index-without-representation": (put("representation", None), "representation"),
    "pin-without-index": (
        both(
            put("parts", ["materials"]),
            put("entries", []),
            put("representation", None),
            put("representation_kind", None),
        ),
        "pin",
    ),
    "representation-without-index": (
        both(put("parts", ["materials"]), put("entries", []), put("pin", None)),
        "representation",
    ),
    "entry-missing": (drop("entries", 0), "index/passages.jsonl"),
    "entry-for-absent-part": (
        put("parts", ["materials", "index", "map"]),
        "questions/questions.jsonl",
    ),
    "entry-twice": (lambda d: d["entries"].append(dict(d["entries"][0])), "twice"),
    "passages-negative": (put("passages", -1), "passages"),
    "topics-negative": (put("topics", -1), "topics"),
    "questions-negative": (put("questions", -1), "questions"),
}


@pytest.mark.parametrize(("change", "cause"), FAULTS.values(), ids=FAULTS.keys())
def test_a_manifest_fault_is_refused_by_name(change, cause):
    data = json.loads(sharing.manifest_bytes(manifest()))
    sharing.read_manifest(json.dumps(data).encode())  # sound before the one change
    changed = copy.deepcopy(data)
    change(changed)
    with pytest.raises(sharing.InvalidBundle, match=cause):
        sharing.read_manifest(json.dumps(changed).encode())


@pytest.mark.parametrize(
    ("raw", "cause"),
    [
        (b"{", "not JSON"),
        (b"\xff\xfe{}", "not JSON"),
        (b"[]", "object"),
        (b'{"format": 1, "parts": ' + b"[" * 100_000 + b"]" * 100_000 + b"}", "JSON|part"),
        (b'{"format": ' + b"9" * 10_000 + b"}", "not JSON"),
    ],
    ids=["broken", "not-utf8", "not-an-object", "too-deep", "huge-number"],
)
def test_bytes_that_are_no_manifest_are_refused(raw, cause):
    with pytest.raises(sharing.InvalidBundle, match=cause):
        sharing.read_manifest(raw)


@pytest.mark.parametrize("depth", [500, 900, 5_000, 20_000, 100_000])
def test_a_deeply_nested_format_is_refused(depth):
    raw = b'{"format": ' + b"[" * depth + b"]" * depth + b"}"
    with pytest.raises(sharing.InvalidBundle):
        sharing.read_manifest(raw)


def test_a_manifest_over_the_limit_is_refused_before_it_is_parsed(monkeypatch):
    raw = sharing.manifest_bytes(manifest())
    monkeypatch.setattr(domain, "MAX_MANIFEST_BYTES", len(raw) - 1)
    with pytest.raises(sharing.InvalidBundle, match="bundle.json is over"):
        sharing.read_manifest(raw)


def test_names_the_scan_accepts_are_accepted():
    data = json.loads(sharing.manifest_bytes(manifest()))
    files(("s1", "build"), ("s1", "notes"), ("s2", "notes/a.pdf"))(data)
    read = sharing.read_manifest(json.dumps(data).encode())
    assert [f.relative_path for f in read.files] == ["build", "notes", "notes/a.pdf"]


def test_a_path_of_64_segments_is_accepted():
    data = json.loads(sharing.manifest_bytes(manifest()))
    path(DEEPEST)(data)
    assert sharing.read_manifest(json.dumps(data).encode()).files[0].relative_path == DEEPEST


def test_a_manifest_in_another_order_reads_in_the_stated_one():
    data = json.loads(sharing.manifest_bytes(manifest()))
    for key in ("parts", "files", "entries"):
        data[key].reverse()
    assert sharing.read_manifest(json.dumps(data).encode()) == manifest()


@pytest.mark.parametrize("parts", [sharing.PARTS, ("index",)])
def test_the_entry_limit_counts_every_entry_of_the_zip(monkeypatch, parts):
    m = manifest(parts)
    # bundle.json, the data entries and, only when they travel, the files
    count = 1 + len(m.entries) + (len(m.files) if "materials" in parts else 0)
    monkeypatch.setattr(domain, "MAX_ENTRIES", count)
    assert sharing.read_manifest(sharing.manifest_bytes(m)) == m
    monkeypatch.setattr(domain, "MAX_ENTRIES", count - 1)
    with pytest.raises(sharing.InvalidBundle, match="entries"):
        sharing.read_manifest(sharing.manifest_bytes(m))


def test_expected_entries_lists_materials_only_when_they_are_a_part():
    data = {e.path: (e.sha256, e.size) for e in manifest().entries}
    assert sharing.expected_entries(manifest()) == data | {
        "materials/slides/curs/c1.pdf": (SHA, 10),
        "materials/slides/notes.md": (SHA, 0),
    }
    assert sharing.expected_entries(manifest(("index",))) == {
        "index/passages.jsonl": (SHA, 1),
        "index/vectors.f32": (SHA, 1),
    }


def test_the_sentence_names_only_the_parts_chosen():
    assert sharing.sentence("apd", sharing.PARTS) == (
        "this bundle contains everything indexed in apd, including its topic map and its "
        "questions with their answers"
    )
    plain = sharing.sentence("apd", ("materials", "index"))
    assert "map" not in plain and "question" not in plain
    mapped = sharing.sentence("apd", ("materials", "index", "map"))
    assert "topic map" in mapped and "question" not in mapped
    lead = "this bundle contains the text indexed in apd"
    tail = ", but not the files themselves"
    assert sharing.sentence("apd", ("index",)) == lead + tail
    assert sharing.sentence("apd", ("index", "map")) == f"{lead}, including its topic map{tail}"
    assert sharing.sentence("apd", ("index", "map", "questions")) == (
        f"{lead}, including its topic map and its questions with their answers{tail}"
    )
    assert sharing.sentence("apd", ("materials",)) == (
        "this bundle contains only the files indexed in apd"
    )


@pytest.mark.parametrize(
    "name", ["apd", "A1", "a_b-c", "9", "", "-a", "_a", "a b", "../x", "apd\n"]
)
def test_the_name_rule_is_the_one_subjects_uses(name):
    def accepts(parse, error):
        try:
            parse(name)
        except error:
            return False
        return True

    ours = bool(domain._NAME.fullmatch(name))
    assert ours == accepts(SubjectName.parse, InvalidSubjectName)
    assert ours == accepts(SourceName.parse, InvalidSourceName)


def test_the_ignored_folders_are_the_scans():
    assert domain.IGNORED_SEGMENTS == IGNORED_DIRS


LONG = "k" * 1_000_000


@pytest.mark.parametrize(
    "change, cause",
    [
        (put(LONG, 1), "bundle.json has an unknown key 'kkk"),
        (put("parts", [LONG]), "the parts are materials, index, map, questions"),
        (put("files", 0, "source", "!" * 1_000_000), "use letters, digits, - and _"),
        (put("files", 0, "relative_path", LONG), "is longer than"),
        (put("files", 0, "relative_path", f".{LONG}"), "starts with '.'"),
        (put("format", int("9" * 4000)), "this Groundly reads 1"),
    ],
    ids=["key", "part", "source", "segment", "path", "format"],
)
def test_a_long_value_is_cut_and_the_cause_stays(change, cause):
    data = json.loads(sharing.manifest_bytes(manifest()))
    change(data)
    with pytest.raises(sharing.InvalidBundle) as refused:
        sharing.read_manifest(json.dumps(data).encode())
    message = str(refused.value)
    assert cause in message and len(message) < 600, message[:600]


WIDE = "/".join(["n" * 249] * 20)  # 4,999 characters, and allowed
DEEP = "\U000e0001" * 4_935 + "/x" * 64  # a character `repr` writes as ten


@pytest.mark.parametrize(
    "paths",
    [
        ("n" * 5_000,),
        (DEEP,),
        (WIDE + "\\",),
        ("." + WIDE,),
        ("dist/" + WIDE,),
        (WIDE, WIDE),
        (WIDE, WIDE.upper()),
        (WIDE, WIDE + "/x"),
    ],
    ids=["segment", "deep", "backslash", "hidden", "ignored", "twice", "case", "file and folder"],
)
def test_a_refusal_over_a_path_of_5000_characters_stays_under_500(paths):
    files = tuple(sharing.BundleFile("slides", path, SHA, 1, None) for path in paths)
    raw = sharing.manifest_bytes(dataclasses.replace(manifest(), files=files))
    with pytest.raises(sharing.InvalidBundle) as refused:
        sharing.read_manifest(raw)
    assert len(str(refused.value)) < 500


@pytest.mark.parametrize("name", ["../x", "", ".", "a/b", "é", "-a", "a" * 65, "x" * 300, 3, None])
def test_a_malformed_index_name_is_refused(name):
    raw = sharing.manifest_bytes(dataclasses.replace(manifest(), representation=name))
    with pytest.raises(sharing.InvalidBundle, match="representation"):
        sharing.read_manifest(raw)


@pytest.mark.parametrize("name", ["by-line", "Default", "a" * 64])
def test_any_well_formed_index_name_is_read(name):
    named = dataclasses.replace(manifest(), representation=name)
    read = sharing.read_manifest(sharing.manifest_bytes(named))
    assert (read.representation, read.format) == (name, 1)
    bare = dataclasses.replace(manifest(("materials",)), representation=name)
    with pytest.raises(sharing.InvalidBundle, match="without the index part"):
        sharing.read_manifest(sharing.manifest_bytes(bare))
