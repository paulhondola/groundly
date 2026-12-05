"""Fast pipeline-logic tests using classes and interfaces directly, avoiding heavy global patching.
Real-worker tests (bge-m3 tokenizer download on a cold cache) live in test_pipeline_slow.py and
are @pytest.mark.slow, excluded from the default/CI run."""

import pytest

from groundly.core.subject import Subject
from groundly.ingestion import pipeline
from groundly.ingestion.pipeline import IngestionPipeline
from groundly.ingestion.results import Status


def test_unsupported_extension_reported_skipped(subject, course, stub_embedder, stub_extractor):
    (course / "archive.xyz").write_bytes(b"\x00\x01")
    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    results = pipe.run([course / "archive.xyz"])
    assert results[0].status == Status.SKIPPED_UNSUPPORTED
    assert "binary" in results[0].detail


def test_docling_suffixes_are_supported(tmp_path):
    from groundly.ingestion.formats import DOCLING_FORMATS, skip_reason

    assert all(suffix.startswith(".") and suffix == suffix.lower() for suffix in DOCLING_FORMATS)
    for suffix in DOCLING_FORMATS:
        f = tmp_path / f"sample{suffix}"
        f.write_bytes(b"\x00\x01")
        assert skip_reason(f) is None


def test_new_plain_text_format_indexes(subject, course, stub_embedder, stub_extractor):
    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    (course / "config.yaml").write_text("course: Deadlock Theory\nweek: 3\n")
    (course / "Page.svelte").write_text("<script>let x = 1;</script>\n")
    (course / "Layout.astro").write_text("---\nconst title = 'Lab';\n---\n")
    (course / "Makefile").write_text("all:\n\tpytest\n")
    results = pipe.run(
        [
            course / "config.yaml",
            course / "Page.svelte",
            course / "Layout.astro",
            course / "Makefile",
        ]
    )
    assert [r.status for r in results] == [Status.INDEXED] * 4


@pytest.mark.parametrize(
    "name,content,expected_in_detail",
    [
        ("uv.lock", b"version = 1\n", ".lock"),
        ("diagram.svg", b"<svg></svg>", ".svg"),
        ("bundle.js.map", b'{"version": 3}', ".map"),
        ("utf16.txt", "notes".encode("utf-16"), "UTF-16"),
        ("binary_no_ext", b"ELF\x00\x01\x02", "binary"),
        ("no_nul.dat", b"\xff\x01\x02\x03", "binary"),
        ("server.key", b"-----BEGIN PRIVATE KEY-----\n", "credentials"),
        ("cert.pem", b"-----BEGIN CERTIFICATE-----\n", "credentials"),
        ("prod.env", b"DB_PASSWORD=x\n", "credentials"),
        ("id_rsa", b"-----BEGIN OPENSSH PRIVATE KEY-----\n", "credentials"),
    ],
)
def test_skipped_text_suffixes_and_binary_files_are_unsupported(
    subject, course, stub_embedder, stub_extractor, name, content, expected_in_detail
):
    target = course / name
    target.write_bytes(content)
    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    [result] = pipe.run([target])
    assert result.status == Status.SKIPPED_UNSUPPORTED
    assert expected_in_detail in result.detail


def test_utf8_multibyte_char_split_across_probe_boundary_is_supported(tmp_path):
    from groundly.ingestion.formats import PLAIN_TEXT_PROBE_BYTES, skip_reason

    f = tmp_path / "notes.custom"
    f.write_bytes(b"a" * (PLAIN_TEXT_PROBE_BYTES - 1) + "ă".encode() + b"\n")
    assert skip_reason(f) is None


def test_legacy_8bit_text_is_supported(tmp_path):
    from groundly.ingestion.formats import skip_reason

    f = tmp_path / "lab1.c"
    f.write_bytes("// Funcţia principală\nint main(void) { return 0; }\n".encode("cp1250"))
    assert skip_reason(f) is None


def test_fifo_is_skipped_without_opening_it(tmp_path):
    import os

    from groundly.ingestion.formats import skip_reason

    fifo = tmp_path / "pipe.txt"
    os.mkfifo(fifo)
    assert skip_reason(fifo) == "not a regular file"


def test_oversized_plain_text_is_skipped(tmp_path, monkeypatch):
    from groundly.ingestion import formats

    monkeypatch.setattr(formats, "PLAIN_TEXT_MAX_BYTES", 10)
    f = tmp_path / "trace.out"
    f.write_text("x" * 11)
    assert "too large" in formats.skip_reason(f)


def test_ocr_lang_reaches_extract(subject, course, stub_embedder, stub_extractor):
    subj = Subject(subject)
    extractor = stub_extractor()
    pipe = IngestionPipeline(subject=subj, extractor=extractor, embedder=stub_embedder())
    pipe.run([course / "notes.txt"], ocr_lang="ro")
    assert extractor.seen_langs == ["ro"]


def test_concurrent_failure_race_does_not_abort_run(
    subject, course, monkeypatch, stub_embedder, connect
):
    """Another process recording the same failing content between our hash check and
    the failure INSERT must not abort the run (regression: raw IntegrityError)."""
    from groundly.ingestion.extract import ExtractionFailure

    class AlwaysFailExtractor:
        def extract(self, path, ocr_lang=None):
            raise ExtractionFailure("no readable text — OCR found nothing to extract")

    subj = Subject(subject)
    pipe = IngestionPipeline(
        subject=subj, extractor=AlwaysFailExtractor(), embedder=stub_embedder()
    )
    pipe.run([course / "notes.txt"])

    # Simulate a stale snapshot by resetting the known hash list to empty
    monkeypatch.setattr(pipe.store, "hash_status", dict)
    results = pipe.run([course / "notes.txt", course / "readme.md"])

    # the race is absorbed and the run continues to the next file
    assert [r.status for r in results] == [Status.EXTRACTION_FAILED, Status.EXTRACTION_FAILED]
    with connect(subject) as conn:
        assert conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 2


def test_copy_failure_is_transient_and_run_continues(
    subject, course, monkeypatch, stub_embedder, stub_extraction, connect
):
    """A materials/ copy failure (disk full, permissions) must be a retryable error
    for that file, not abort the whole run (regression: uncaught OSError)."""

    def broken_copy(*args, **kwargs):
        raise OSError("disk full")

    class NormalExtractor:
        def extract(self, path, ocr_lang=None):
            return stub_extraction()

    monkeypatch.setattr(pipeline, "_copy_to_materials", broken_copy)
    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=NormalExtractor(), embedder=stub_embedder())
    results = pipe.run([course])
    assert [r.status for r in results] == [
        Status.ERROR,
        Status.ERROR,
    ]  # both files reported, no crash
    with connect(subject) as conn:
        assert conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 0  # retryable


def test_hardlink_into_materials_does_not_crash(subject, tmp_path, stub_embedder, stub_extraction):
    """A hard link shares its target's inode: copying it onto the materials/ original
    raises SameFileError under a resolve()-based check (regression) — samefile treats
    it as already in place."""
    import os

    class NormalExtractor:
        def extract(self, path, ocr_lang=None):
            return stub_extraction()

    subj = Subject(subject)
    stored = subj.materials_dir / "lec.txt"
    stored.write_text("Lamport clocks order events without synchronized time.")
    src = tmp_path / "lec.txt"
    os.link(stored, src)

    pipe = IngestionPipeline(subject=subj, extractor=NormalExtractor(), embedder=stub_embedder())
    results = pipe.run([src])
    assert results[0].status == Status.INDEXED


def test_symlink_not_followed(subject, course, tmp_path, stub_embedder, stub_extractor):
    secret = tmp_path / "secret.txt"
    secret.write_text("private key material")
    (course / "link.txt").symlink_to(secret)

    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    results = pipe.run([course / "link.txt"])
    assert results[0].status == Status.SKIPPED_UNSUPPORTED
    assert "symlink" in results[0].detail


def test_default_deny_list_prunes_junk_dirs(subject, course, stub_embedder, stub_extractor):
    (course / ".venv" / "lib").mkdir(parents=True)
    (course / ".venv" / "lib" / "foo.py").write_text("junk")
    (course / "dist").mkdir()
    (course / "dist" / "bundle.js").write_text("junk")

    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    results = pipe.run([course])
    indexed_names = {r.path.name for r in results if r.status == Status.INDEXED}
    assert indexed_names == {"notes.txt", "readme.md"}


def test_hidden_dir_and_file_skipped_by_default(subject, course, stub_embedder, stub_extractor):
    (course / ".hidden_dir").mkdir()
    (course / ".hidden_dir" / "secret.txt").write_text("junk")
    (course / ".DS_Store").write_text("junk")

    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    results = pipe.run([course])
    indexed_names = {r.path.name for r in results if r.status == Status.INDEXED}
    assert indexed_names == {"notes.txt", "readme.md"}


def test_groundlyignore_prunes_dir_and_skips_glob_match(
    subject, course, stub_embedder, stub_extractor
):
    (course / "scratch").mkdir()
    (course / "scratch" / "junk.txt").write_text("junk")
    (course / "draft.tmp.md").write_text("junk")
    (course / ".groundlyignore").write_text("scratch\n*.tmp.md\n")

    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    results = pipe.run([course])
    indexed_names = {r.path.name for r in results if r.status == Status.INDEXED}
    assert indexed_names == {"notes.txt", "readme.md"}


def test_groundlyignore_comments_and_blank_lines_are_inert(
    subject, course, stub_embedder, stub_extractor
):
    (course / ".groundlyignore").write_text("# a comment\n\n   \n")

    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    results = pipe.run([course])
    indexed_names = {r.path.name for r in results if r.status == Status.INDEXED}
    assert indexed_names == {"notes.txt", "readme.md"}


def test_explicit_path_wins_over_ignore_pattern(subject, course, stub_embedder, stub_extractor):
    (course / "draft.tmp.md").write_text("Deadlock notes worth indexing.")
    (course / ".groundlyignore").write_text("*.tmp.md\n")

    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    results = pipe.run([course / "draft.tmp.md"])
    assert results[0].status == Status.INDEXED


def test_on_discovered_and_terminal_events_match_file_count(
    subject, course, stub_embedder, stub_extractor
):
    discovered: list[int] = []
    terminal_events: list[str] = []

    def on_discovered(total):
        discovered.append(total)

    def on_event(path, stage):
        if stage in set(Status):
            terminal_events.append(stage)

    subj = Subject(subject)
    pipe = IngestionPipeline(
        subject=subj,
        extractor=stub_extractor(),
        embedder=stub_embedder(),
        on_event=on_event,
        on_discovered=on_discovered,
    )
    pipe.run([course])

    assert discovered == [2]  # notes.txt, readme.md
    assert len(terminal_events) == discovered[0]


def test_on_discovered_counts_only_remaining_files_on_reindex(
    subject, course, stub_embedder, stub_extractor
):
    subj = Subject(subject)
    IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder()).run(
        [course]
    )

    (course / "week2.txt").write_text("Lamport timestamps.")
    (course / "junk.bin").write_bytes(b"\x00\x01")

    discovered: list[int] = []
    terminal_events: list[str] = []
    results = IngestionPipeline(
        subject=subj,
        extractor=stub_extractor(),
        embedder=stub_embedder(),
        on_event=lambda _path, stage: (
            terminal_events.append(stage) if stage in set(Status) else None
        ),
        on_discovered=discovered.append,
    ).run([course])

    assert discovered == [1]
    assert terminal_events == [Status.INDEXED]
    assert {r.path.name: r.status for r in results} == {
        "notes.txt": Status.SKIPPED_DUPLICATE,
        "readme.md": Status.SKIPPED_DUPLICATE,
        "week2.txt": Status.INDEXED,
        "junk.bin": Status.SKIPPED_UNSUPPORTED,
    }


def test_on_discovered_counts_only_failed_files_on_retry_failed(
    subject, tmp_path, stub_embedder, stub_extraction
):
    from groundly.ingestion.extract import ExtractionFailure

    course = tmp_path / "course3"
    course.mkdir()
    (course / "a.txt").write_text("alpha")
    (course / "b.txt").write_text("beta")
    (course / "c.txt").write_text("gamma")

    class FailOnB:
        def extract(self, path, ocr_lang=None):
            if path.name == "b.txt":
                raise ExtractionFailure("no readable text — OCR found nothing to extract")
            return stub_extraction()

    class Succeed:
        def extract(self, path, ocr_lang=None):
            return stub_extraction()

    subj = Subject(subject)
    IngestionPipeline(subject=subj, extractor=FailOnB(), embedder=stub_embedder()).run([course])

    discovered: list[int] = []
    terminal_events: list[str] = []
    results = IngestionPipeline(
        subject=subj,
        extractor=Succeed(),
        embedder=stub_embedder(),
        on_event=lambda _path, stage: (
            terminal_events.append(stage) if stage in set(Status) else None
        ),
        on_discovered=discovered.append,
    ).run([course], retry_failed=True)

    assert discovered == [1]
    assert terminal_events == [Status.INDEXED]
    assert [r.status for r in results] == [
        Status.SKIPPED_DUPLICATE,
        Status.INDEXED,
        Status.SKIPPED_DUPLICATE,
    ]


def test_on_discovered_counts_zero_when_nothing_remains(
    subject, course, stub_embedder, stub_extractor
):
    subj = Subject(subject)
    IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder()).run(
        [course]
    )

    discovered: list[int] = []
    terminal_events: list[str] = []
    results = IngestionPipeline(
        subject=subj,
        extractor=stub_extractor(),
        embedder=stub_embedder(),
        on_event=lambda _path, stage: (
            terminal_events.append(stage) if stage in set(Status) else None
        ),
        on_discovered=discovered.append,
    ).run([course])

    assert discovered == [0]
    assert terminal_events == []
    assert [r.status for r in results] == [Status.SKIPPED_DUPLICATE, Status.SKIPPED_DUPLICATE]


def test_on_discovered_counts_same_content_siblings_once(
    subject, tmp_path, stub_embedder, stub_extractor
):
    dup = tmp_path / "dup_progress"
    dup.mkdir()
    for name in ("a.txt", "b.txt"):
        (dup / name).write_text("identical content")

    subj = Subject(subject)
    discovered_fail: list[int] = []
    events_fail: list[str] = []
    results_fail = IngestionPipeline(
        subject=subj,
        extractor=_AlwaysFail(),
        embedder=stub_embedder(),
        on_event=lambda _path, stage: events_fail.append(stage) if stage in set(Status) else None,
        on_discovered=discovered_fail.append,
    ).run([dup])

    assert discovered_fail == [1]
    assert events_fail == [Status.EXTRACTION_FAILED]
    assert [r.status for r in results_fail] == [Status.EXTRACTION_FAILED, Status.SKIPPED_FAILED]

    discovered_retry: list[int] = []
    events_retry: list[str] = []
    results_retry = IngestionPipeline(
        subject=subj,
        extractor=stub_extractor(),
        embedder=stub_embedder(),
        on_event=lambda _path, stage: events_retry.append(stage) if stage in set(Status) else None,
        on_discovered=discovered_retry.append,
    ).run([dup], retry_failed=True)

    assert discovered_retry == [1]
    assert events_retry == [Status.INDEXED]
    assert [r.status for r in results_retry] == [Status.INDEXED, Status.SKIPPED_DUPLICATE]


def test_retry_failed_preserves_unretried_failure_rows_until_processed(
    subject, tmp_path, stub_embedder, connect
):
    course = tmp_path / "interrupt"
    course.mkdir()
    (course / "a.txt").write_text("alpha")
    (course / "b.txt").write_text("beta")

    subj = Subject(subject)
    IngestionPipeline(subject=subj, extractor=_AlwaysFail(), embedder=stub_embedder()).run([course])

    class InterruptOnA:
        def extract(self, path, ocr_lang=None):
            if path.name == "a.txt":
                raise KeyboardInterrupt
            raise AssertionError("should not reach b.txt")

    with pytest.raises(KeyboardInterrupt):
        IngestionPipeline(subject=subj, extractor=InterruptOnA(), embedder=stub_embedder()).run(
            [course], retry_failed=True
        )

    with connect(subject) as conn:
        rows = conn.execute("SELECT filename, status FROM materials ORDER BY filename").fetchall()
    assert [(r["filename"], r["status"]) for r in rows] == [("b.txt", "extraction_failed")]


def test_uninitialized_subject_names_the_fix(
    monkeypatch, tmp_path, course, stub_embedder, stub_extractor
):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home2"))
    subj = Subject("NOPE")
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    with pytest.raises(RuntimeError, match="groundly index NOPE"):
        pipe.run([course])


# --- --retry-failed ------------------------------------------------------------------


class _AlwaysFail:
    def extract(self, path, ocr_lang=None):
        from groundly.ingestion.extract import ExtractionFailure

        raise ExtractionFailure("no readable text — OCR found nothing to extract")


def _fail_once(subject, course, stub_embedder):
    subj = Subject(subject)
    IngestionPipeline(subject=subj, extractor=_AlwaysFail(), embedder=stub_embedder()).run(
        [course / "notes.txt"]
    )
    return subj


def test_failed_file_skipped_without_flag_names_the_flag(
    subject, course, stub_embedder, stub_extractor
):
    subj = _fail_once(subject, course, stub_embedder)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    [result] = pipe.run([course / "notes.txt"])
    assert result.status == Status.SKIPPED_FAILED
    assert result.detail.endswith("re-run with --retry-failed")


def test_retry_failed_reextracts_and_indexes(
    subject, course, stub_embedder, stub_extractor, connect
):
    subj = _fail_once(subject, course, stub_embedder)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    [result] = pipe.run([course / "notes.txt"], retry_failed=True)
    assert result.status == Status.INDEXED
    with connect(subject) as conn:
        statuses = [r[0] for r in conn.execute("SELECT status FROM materials")]
    assert statuses == ["indexed"]


def test_retry_failed_that_fails_again_records_one_failed_row(
    subject, course, stub_embedder, connect
):
    subj = _fail_once(subject, course, stub_embedder)
    pipe = IngestionPipeline(subject=subj, extractor=_AlwaysFail(), embedder=stub_embedder())
    [result] = pipe.run([course / "notes.txt"], retry_failed=True)
    assert result.status == Status.EXTRACTION_FAILED
    with connect(subject) as conn:
        assert conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 1


def test_retry_failed_extracts_same_content_sibling_once(subject, tmp_path, stub_embedder):
    """Two identical files: a retry run re-extracts the content once; the sibling is a skip
    and must not replace the failure row just written."""
    course = tmp_path / "dup"
    course.mkdir()
    for name in ("a.txt", "b.txt"):
        (course / name).write_text("same content")

    class CountingFail(_AlwaysFail):
        def __init__(self):
            self.seen = []

        def extract(self, path, ocr_lang=None):
            self.seen.append(path.name)
            return super().extract(path, ocr_lang)

    subj = Subject(subject)
    IngestionPipeline(subject=subj, extractor=CountingFail(), embedder=stub_embedder()).run(
        [course]
    )
    retry = CountingFail()
    results = IngestionPipeline(subject=subj, extractor=retry, embedder=stub_embedder()).run(
        [course], retry_failed=True
    )
    assert retry.seen == ["a.txt"]
    assert [r.status for r in results] == [Status.EXTRACTION_FAILED, Status.SKIPPED_FAILED]


def test_run_closes_the_extractor_it_created(
    monkeypatch, subject, course, stub_embedder, stub_extractor
):
    closed = []

    def recording(*args, **kwargs):
        ext = stub_extractor()
        ext.close = lambda: closed.append(ext)
        return ext

    monkeypatch.setattr(pipeline, "SubprocessExtractor", recording)
    subj = Subject(subject)
    IngestionPipeline(subject=subj, embedder=stub_embedder()).run([course / "notes.txt"])
    assert len(closed) == 1

    injected = recording()
    IngestionPipeline(subject=subj, extractor=injected, embedder=stub_embedder()).run(
        [course / "notes.txt"]
    )
    assert injected not in closed


def test_a_name_with_a_colon_or_backslash_is_stored_safely(
    subject, course, stub_embedder, stub_extractor
):
    # Finder stores a typed "/" as ":"; ":" names a drive on Windows and "\\" separates paths
    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    (course / "Week 1: Intro.txt").write_text("intro notes\n")
    (course / "a\\b.txt").write_text("other notes\n")
    results = pipe.run([course / "Week 1: Intro.txt", course / "a\\b.txt"])

    assert [r.status for r in results] == [Status.INDEXED] * 2
    stored = sorted(p.name for p in subj.materials_dir.iterdir())
    assert stored == ["Week 1- Intro.txt", "a-b.txt"]
