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


def _seed_populated_state(subject: str, course, stub_embedder, stub_extractor, ocr_lang=None):
    """Index `notes.txt` and seed a topic, question bank, and progress attempt."""
    from groundly.core.progress import AnswerWrite, ProgressStore
    from groundly.core.store import QuestionWrite, SubjectStore, TopicWrite

    subj = Subject(subject)
    pipe = IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder())
    [res] = pipe.run([course / "notes.txt"], ocr_lang=ocr_lang)
    assert res.status == Status.INDEXED

    store_obj = SubjectStore(subj.store_db_path)
    store_obj.replace_tree([TopicWrite(None, "Deadlock", "Four conditions", [1])])
    store_obj.add_questions(
        1,
        [
            QuestionWrite(
                "single",
                "What causes deadlock?",
                None,
                None,
                [("circular wait", True), ("a fast CPU", False)],
                [1],
            )
        ],
    )
    ProgressStore(subj.progress_db_path).add_attempt(
        "tok-1", None, [AnswerWrite(1, 1, "single", [1], True)]
    )
    return subj


def _snapshot_subject_state(subj: Subject) -> dict:
    from groundly.core.progress import ProgressStore
    from groundly.core.store import SubjectStore

    store_obj = SubjectStore(subj.store_db_path)
    progress = ProgressStore(subj.progress_db_path)
    return {
        "manifest": subj.manifest_path.read_bytes(),
        "materials": sorted((p.name, p.read_bytes()) for p in subj.materials_dir.iterdir()),
        "store_materials": [dict(r) for r in store_obj.list_materials()],
        "tree": store_obj.tree(),
        "questions": store_obj.questions(),
        "attempts": progress.attempts(),
        "answers": progress.answers(),
    }


@pytest.mark.parametrize(
    ("setup_case", "call_kwargs", "expected_stage"),
    [
        pytest.param(
            {"init_ocr": None, "manifest_patch": {}},
            {"ocr_lang": "en"},
            "extract",
            id="bundled-defaults-to-explicit-ocr-lang",
        ),
        pytest.param(
            {"init_ocr": "ro", "manifest_patch": {}},
            {"ocr_lang": "en"},
            "extract",
            id="explicit-ocr-lang-drift",
        ),
        pytest.param(
            {"init_ocr": None, "manifest_patch": {"reader": "mineru"}},
            {},
            "extract",
            id="unsupported-recorded-reader",
        ),
        pytest.param(
            {"init_ocr": None, "manifest_patch": {"chunk_max_tokens": 256}},
            {},
            "chunk",
            id="chunk-size-drift",
        ),
        pytest.param(
            {"init_ocr": None, "manifest_patch": {"hf_revision": "stale-revision"}},
            {},
            "embed",
            id="model-pin-drift",
        ),
    ],
)
def test_populated_subject_refuses_incompatible_run_with_unchanged_and_new_source(
    subject, course, stub_embedder, stub_extractor, setup_case, call_kwargs, expected_stage
):
    from groundly.ingestion.pipeline import CompatibilityError

    subj = _seed_populated_state(
        subject, course, stub_embedder, stub_extractor, ocr_lang=setup_case["init_ocr"]
    )
    manifest = subj.load_manifest()
    patch = setup_case["manifest_patch"]
    if "reader" in patch:
        manifest.reader = patch["reader"]
    if "chunk_max_tokens" in patch:
        manifest.chunking.max_tokens = patch["chunk_max_tokens"]
    if "hf_revision" in patch:
        manifest.embedding.hf_revision = patch["hf_revision"]
    subj.save_manifest(manifest)

    before = _snapshot_subject_state(subj)

    class SpyExtractor:
        def __init__(self):
            self.called = False

        def extract(self, path, ocr_lang=None):
            self.called = True
            raise AssertionError("extractor must not run on incompatible subject")

    spy_ext = SpyExtractor()
    spy_emb = stub_embedder()
    discovered: list[int] = []
    pipe = IngestionPipeline(
        subject=subj, extractor=spy_ext, embedder=spy_emb, on_discovered=discovered.append
    )
    with pytest.raises(CompatibilityError) as exc:
        pipe.run([course / "notes.txt", course / "readme.md"], **call_kwargs)

    assert exc.value.stage == expected_stage
    assert expected_stage in str(exc.value)
    assert "fresh subject" in str(exc.value)
    assert not spy_ext.called
    assert spy_emb.encoded == []
    assert discovered == []
    assert _snapshot_subject_state(subj) == before


def test_direct_pipeline_preserves_ocr_lang_when_omitted_and_allows_title_edit(
    subject, course, stub_embedder, stub_extractor
):
    subj = Subject(subject)
    ext1 = stub_extractor()
    IngestionPipeline(subject=subj, extractor=ext1, embedder=stub_embedder()).run(
        [course / "notes.txt"], ocr_lang="ro"
    )
    assert subj.load_manifest().reader == "docling"
    assert subj.load_manifest().ocr.lang == ["ro"]

    manifest = subj.load_manifest()
    manifest.title = "Distributed Algorithms"
    subj.save_manifest(manifest)

    ext2 = stub_extractor()
    results = IngestionPipeline(subject=subj, extractor=ext2, embedder=stub_embedder()).run(
        [course / "notes.txt", course / "readme.md"]
    )
    assert [r.status for r in results] == [Status.SKIPPED_DUPLICATE, Status.INDEXED]
    assert ext2.seen_langs == ["ro"]
    assert subj.load_manifest().title == "Distributed Algorithms"


def test_unsupported_requested_reader_refused_before_manifest_or_store_mutation(
    subject, course, stub_embedder, stub_extractor
):
    subj = Subject(subject)
    # Even if a manifest names an untrusted reader, unknown identity never authorizes execution.
    manifest = subj.load_manifest()
    manifest.reader = "evil-reader"
    manifest.ocr.lang = ["ro"]
    subj.save_manifest(manifest)
    before_manifest = subj.manifest_path.read_bytes()

    ext = stub_extractor()
    pipe = IngestionPipeline(subject=subj, extractor=ext, embedder=stub_embedder())
    with pytest.raises(ValueError, match="unsupported reader"):
        pipe.run([course / "notes.txt"], ocr_lang="en", reader="evil-reader")

    assert ext.seen_paths == []
    assert subj.manifest_path.read_bytes() == before_manifest


def test_stale_manifest_counts_do_not_bypass_or_block_compatibility(
    subject, course, stub_embedder, stub_extractor
):
    # Case 1: populated store.db (1 indexed row), stale counts.materials = 0 -> MUST refuse.
    subj = _seed_populated_state(subject, course, stub_embedder, stub_extractor, ocr_lang="ro")
    manifest = subj.load_manifest()
    manifest.counts.materials = 0
    manifest.counts.chunks = 0
    subj.save_manifest(manifest)
    before = _snapshot_subject_state(subj)

    from groundly.ingestion.pipeline import CompatibilityError

    with pytest.raises(CompatibilityError, match="extract"):
        IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder()).run(
            [course / "readme.md"], ocr_lang="en"
        )
    assert _snapshot_subject_state(subj) == before

    # Case 2: empty store.db (0 indexed rows), stale counts.materials = 5 -> MUST allow update.
    from groundly.core.store import SubjectStore

    store_obj = SubjectStore(subj.store_db_path)
    for row in store_obj.list_materials():
        store_obj.remove_material(row["id"])
    (subj.materials_dir / "notes.txt").unlink()
    manifest = subj.load_manifest()
    manifest.counts.materials = 5
    subj.save_manifest(manifest)

    [res] = IngestionPipeline(
        subject=subj, extractor=stub_extractor(), embedder=stub_embedder()
    ).run([course / "readme.md"], ocr_lang="en")
    assert res.status == Status.INDEXED
    updated = subj.load_manifest()
    assert updated.ocr.lang == ["en"]
    assert updated.reader == "docling"
    assert updated.counts.materials == 1


def test_empty_subject_after_failed_first_choice_allows_correction_and_preserves_when_omitted(
    subject, course, stub_embedder, stub_extractor
):
    subj = Subject(subject)
    # Failed first run with wrong OCR language leaves 0 indexed rows (1 extraction_failed).
    IngestionPipeline(subject=subj, extractor=_AlwaysFail(), embedder=stub_embedder()).run(
        [course / "notes.txt"], ocr_lang="fr"
    )
    assert subj.load_manifest().ocr.lang == ["fr"]
    assert subj.load_manifest().reader == "docling"

    # Retrying with omitted ocr_lang preserves the recorded "fr".
    class RecordingFail(_AlwaysFail):
        def __init__(self):
            self.langs = []

        def extract(self, path, ocr_lang=None):
            self.langs.append(ocr_lang)
            return super().extract(path, ocr_lang)

    rec = RecordingFail()
    IngestionPipeline(subject=subj, extractor=rec, embedder=stub_embedder()).run(
        [course / "notes.txt"], retry_failed=True
    )
    assert rec.langs == ["fr"]

    # Correcting on the empty subject (failed-only rows) updates manifest before retry deletion.
    good_ext = stub_extractor()
    [res] = IngestionPipeline(subject=subj, extractor=good_ext, embedder=stub_embedder()).run(
        [course / "notes.txt"], ocr_lang="ro", retry_failed=True
    )
    assert res.status == Status.INDEXED
    assert good_ext.seen_langs == ["ro"]
    assert subj.load_manifest().ocr.lang == ["ro"]


def test_empty_legacy_subject_records_docling_before_indexing(
    subject, course, stub_embedder, stub_extractor
):
    import json

    subj = Subject(subject)
    data = json.loads(subj.manifest_path.read_text())
    data.pop("reader", None)
    subj.manifest_path.write_text(json.dumps(data))
    assert subj.load_manifest().reader is None

    IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder()).run(
        [course / "notes.txt"]
    )
    assert subj.load_manifest().reader == "docling"


def test_hostile_manifest_never_loads_code_or_triggers_model_download(
    subject, course, monkeypatch, stub_embedder, stub_extractor
):
    import importlib
    import subprocess

    import huggingface_hub

    from groundly.ingestion.pipeline import CompatibilityError

    subj = _seed_populated_state(subject, course, stub_embedder, stub_extractor)
    manifest = subj.load_manifest()
    manifest.reader = "nonexistent_evil_plugin:Explode"
    manifest.embedding.model = "evil/untrusted-model"
    manifest.embedding.hf_revision = "deadbeef"
    subj.save_manifest(manifest)

    def _forbid(*args, **kwargs):
        raise AssertionError("hostile manifest must not load code, spawn worker, or download")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", _forbid)
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", _forbid)
    monkeypatch.setattr(subprocess, "Popen", _forbid)
    real_import = importlib.import_module

    def guarded_import(name, *args, **kwargs):
        if "nonexistent_evil_plugin" in name:
            raise AssertionError("hostile reader must never be imported")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", guarded_import)

    # Note: default extractor=None and embedder=None (no stubs injected).
    with pytest.raises(CompatibilityError, match="extract"):
        IngestionPipeline(subject=subj).run([course / "notes.txt", course / "readme.md"])


def test_pipeline_rejects_short_extra_wrong_dim_and_nonfinite_streams_with_no_partial_commit(
    subject, course, stub_extractor, connect
):
    import numpy as np

    from groundly.core.manifest import EMBEDDING_DIM
    from groundly.ingestion.extract import ChunkData, Extraction
    from groundly.llm.embeddings import ModelOutputError

    def _two_chunk_ext():
        return stub_extractor(
            Extraction(
                pages=1,
                chunks=[
                    ChunkData("first chunk", "Sec", 1, 2),
                    ChunkData("second chunk", "Sec", 1, 2),
                ],
            )
        )

    valid_row = np.zeros(EMBEDDING_DIM, dtype=np.float32)
    valid_row[0] = 1.0

    bad_streams = [
        # short stream (1 instead of 2)
        lambda _texts: iter([(valid_row, {1: 0.5})]),
        # extra stream (3 instead of 2)
        lambda _texts: iter([(valid_row, {1: 0.5}), (valid_row, {1: 0.5}), (valid_row, {1: 0.5})]),
        # wrong dimension
        lambda _texts: iter([(valid_row, {1: 0.5}), (np.ones(4, dtype=np.float32), {1: 0.5})]),
        # late non-finite dense value
        lambda _texts: iter(
            [
                (valid_row, {1: 0.5}),
                (np.full(EMBEDDING_DIM, float("nan"), dtype=np.float32), {1: 0.5}),
            ]
        ),
        # late non-finite sparse weight
        lambda _texts: iter([(valid_row, {1: 0.5}), (valid_row, {1: float("inf")})]),
    ]

    subj = Subject(subject)
    for make_stream in bad_streams:

        class _SpyStreamEmbedder:
            def __init__(self, factory):
                self._factory = factory
                self.closed = False

            def encode_stream(self, texts, batch_size=64):
                it = self._factory(texts)
                try:
                    yield from it
                finally:
                    self.closed = True

        emb = _SpyStreamEmbedder(make_stream)
        pipe = IngestionPipeline(
            subject=subj,
            extractor=_two_chunk_ext(),
            embedder=emb,
        )
        with pytest.raises(ModelOutputError):
            pipe.run([course / "notes.txt"])
        assert emb.closed is True, "stream iterator must be closed on ModelOutputError"
        with connect(subject) as conn:
            assert conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM sparse_terms").fetchone()[0] == 0


def test_pipeline_streams_numpy_rows_and_preserves_bge_lazy_user_tracking(
    subject, course, stub_extractor, monkeypatch
):
    import numpy as np

    from groundly.core.manifest import EMBEDDING_DIM
    from groundly.ingestion.extract import ChunkData, Extraction
    from groundly.llm.embeddings import BgeM3Embedder, ModelOutputError

    class _GoodBackend:
        def encode(self, texts, batch_size=1, return_dense=True, return_sparse=True):
            row = np.zeros(EMBEDDING_DIM, dtype=np.float32)
            row[0] = 1.0
            return {
                "dense_vecs": np.stack([row] * len(texts)),
                "lexical_weights": [{1: 0.5}] * len(texts),
            }

    class _LateFailBackend:
        def __init__(self):
            self.batches = 0

        def encode(self, texts, batch_size=1, return_dense=True, return_sparse=True):
            self.batches += 1
            if self.batches == 1:
                row = np.zeros(EMBEDDING_DIM, dtype=np.float32)
                row[0] = 1.0
                return {
                    "dense_vecs": np.stack([row] * len(texts)),
                    "lexical_weights": [{1: 0.5}] * len(texts),
                }
            bad = np.full(EMBEDDING_DIM, float("nan"), dtype=np.float32)
            return {
                "dense_vecs": np.stack([bad] * len(texts)),
                "lexical_weights": [{1: 0.5}] * len(texts),
            }

    chunks = [ChunkData(f"chunk {i}", "Sec", 1, 2) for i in range(70)]  # > default batch_size=64

    # Happy path: verify streamed rows arrive at store.add_indexed as NumPy arrays (never boxed)
    good_emb = BgeM3Embedder()
    good_emb._model = _GoodBackend()
    good_subj = Subject(subject)
    pipe_ok = IngestionPipeline(
        subject=good_subj,
        extractor=stub_extractor(Extraction(pages=1, chunks=chunks)),
        embedder=good_emb,
    )
    seen_types: list[type] = []
    real_add_indexed = pipe_ok.store.add_indexed

    def spy_add_indexed(filename, sha256, pages, chunk_list, vectors):
        def _observe():
            for vec, weights in vectors:
                seen_types.append(type(vec))
                yield vec, weights

        return real_add_indexed(filename, sha256, pages, chunk_list, _observe())

    monkeypatch.setattr(pipe_ok.store, "add_indexed", spy_add_indexed)
    [res] = pipe_ok.run([course / "notes.txt"])
    assert res.status == Status.INDEXED
    assert len(seen_types) == 70
    assert all(t is np.ndarray for t in seen_types)
    assert good_emb._users == 0

    # Failure path: late failure in second batch rolls back and releases _users
    bad_emb = BgeM3Embedder()
    bad_emb._model = _LateFailBackend()
    pipe_bad = IngestionPipeline(
        subject=good_subj,
        extractor=stub_extractor(Extraction(pages=1, chunks=chunks)),
        embedder=bad_emb,
    )
    with pytest.raises(ModelOutputError):
        pipe_bad.run([course / "readme.md"])
    assert bad_emb._users == 0
