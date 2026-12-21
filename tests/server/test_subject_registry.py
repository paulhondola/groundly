from pathlib import Path

import pytest
from groundly_server.modules.subjects import (
    Manifest,
    Source,
    SourceName,
    SourcesFileInvalid,
    check_link,
)
from groundly_server.modules.subjects.adapters import FileRegistry
from groundly_server.modules.subjects.domain import (
    InvalidSourceName,
    SourceNameTaken,
    SourceNested,
)


def test_source_names_derive_from_the_folder():
    assert SourceName.derive(Path("/x/Operating Systems")) == "Operating-Systems"
    assert SourceName.derive(Path("/x/__Labs (2026)__")) == "Labs-2026"
    assert SourceName.derive(Path("/x/ăîș")) == "source"
    with pytest.raises(InvalidSourceName):
        SourceName.parse("-bad")


def test_nested_or_containing_folders_and_taken_names_are_refused(tmp_path):
    (tmp_path / "corpus" / "Labs").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    a = Source("corpus", tmp_path / "corpus")
    with pytest.raises(SourceNested, match="inside source corpus"):
        check_link([a], tmp_path / "corpus" / "Labs", "Labs")
    with pytest.raises(SourceNested, match="contains source corpus"):
        check_link([a], tmp_path, "root")
    with pytest.raises(SourceNameTaken, match="--name"):
        check_link([a], tmp_path / "other", "corpus")
    check_link([a], tmp_path / "other", "other")


def test_manifest_and_sources_round_trip_atomically(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", "Operating Systems", "2026-12-10T00:00:00+00:00"))
    src = Source("lab-1", tmp_path / 'a "b" c')
    reg.write_sources("os", [src])
    assert reg.manifest("os").title == "Operating Systems"
    assert reg.sources("os") == [src]
    assert not list((tmp_path / "subjects" / "os").glob("*.tmp"))


def _bad(tmp_path, body: str) -> FileRegistry:
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    (tmp_path / "subjects/os/sources.toml").write_text(body)
    return reg


def test_a_malformed_sources_file_names_the_entry(tmp_path):
    reg = _bad(
        tmp_path, '[[sources]]\nname = "a"\nmode = "linked"\npath = "rel/x"\ncolour = "red"\n'
    )
    with pytest.raises(SourcesFileInvalid, match=r"source a: unknown key 'colour'"):
        reg.sources("os")
    assert isinstance(reg.manifests()[0], SourcesFileInvalid)


@pytest.mark.parametrize(
    ("body", "match"),
    [
        ('name = "a"\nmode = "linked"\npath = "rel/x"', r"source a: path 'rel/x' is not absolute"),
        (
            'name = "a"\nmode = "copy"\npath = "/x"',
            r"source a: mode 'copy' is not 'linked' or 'copied'",
        ),
        ('name = "-a"\nmode = "linked"\npath = "/x"', r"source -a: invalid source name"),
    ],
)
def test_invalid_entries_are_named(tmp_path, body, match):
    reg = _bad(tmp_path, f"[[sources]]\n{body}\n")
    with pytest.raises(SourcesFileInvalid, match=match):
        reg.sources("os")


def test_duplicate_and_nested_entries_are_refused(tmp_path):
    one = '[[sources]]\nname = "a"\nmode = "linked"\npath = "/x"\n'
    reg = _bad(tmp_path, one + one)
    with pytest.raises(SourcesFileInvalid, match="source a: name appears twice"):
        reg.sources("os")
    nested = one + '[[sources]]\nname = "b"\nmode = "linked"\npath = "/x/y"\n'
    reg = _bad(tmp_path, nested)
    with pytest.raises(SourcesFileInvalid, match="source b: nests with source a"):
        reg.sources("os")


def test_control_characters_in_a_path_round_trip(tmp_path):
    reg = FileRegistry(tmp_path)
    src = Source("lab-1", tmp_path / "a\x7fb\x01c\u00e9")
    reg.write_sources("os", [src])
    assert reg.sources("os") == [src]


@pytest.mark.parametrize("body", ["{not json", "[1, 2]", '{"name": "os"}', "\xff"])
def test_an_unreadable_manifest_is_named(tmp_path, body):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    (tmp_path / "subjects/os/manifest.json").write_bytes(body.encode("latin-1"))
    with pytest.raises(SourcesFileInvalid, match=r"manifest\.json: manifest: "):
        reg.manifest("os")


def test_a_folder_without_a_manifest_is_leftover_not_a_subject(tmp_path):
    (tmp_path / "subjects/old").mkdir(parents=True)
    reg = FileRegistry(tmp_path)
    assert reg.leftover("old") and reg.manifest("old") is None and reg.manifests() == []


def test_remove_deletes_only_the_subject_folder(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    reg.write_manifest(Manifest("db", None, "t"))
    reg.remove("os")
    assert reg.manifest("os") is None and reg.manifest("db") is not None
    assert [m.name for m in reg.manifests()] == ["db"]


@pytest.mark.parametrize(
    "body",
    [
        'sources = "x"\n',
        "[[sources]]\nname = 5\nmode = 'linked'\npath = '/x'\n",
        "[[sources]]\nname = 'a'\nmode = 'linked'\npath = 5\n",
        "[[sources\n",
    ],
)
def test_wrong_typed_or_broken_toml_is_sources_file_invalid(tmp_path, body):
    with pytest.raises(SourcesFileInvalid):
        _bad(tmp_path, body).sources("os")


def test_remove_never_follows_a_symlinked_subject_folder(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    (tmp_path / "subjects").mkdir()
    (tmp_path / "subjects" / "os").symlink_to(outside, target_is_directory=True)
    reg = FileRegistry(tmp_path)
    reg.remove("os")
    assert (outside / "keep.txt").exists() and not (tmp_path / "subjects" / "os").exists()
    reg.remove("os")  # already missing is fine


def test_remove_reports_a_failed_delete(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    folder = tmp_path / "subjects" / "os"
    folder.chmod(0o500)
    try:
        with pytest.raises(OSError):
            reg.remove("os")
    finally:
        folder.chmod(0o700)


def test_a_copied_source_is_stored_without_a_path(tmp_path):
    reg = FileRegistry(tmp_path)
    src = Source("notes", reg.copy_path("os", "notes"), "copied")
    assert src.path == tmp_path.resolve() / "subjects/os/materials/notes"
    reg.write_sources("os", [src])
    assert "path" not in (tmp_path / "subjects/os/sources.toml").read_text()
    assert reg.sources("os") == [src]


@pytest.mark.parametrize(
    ("body", "match"),
    [
        ('name = "a"\nmode = "copied"\npath = "/x"', r"source a: a copied source has no path"),
        ('name = "a"\nmode = "linked"', r"source a: missing key 'path'"),
    ],
)
def test_a_copied_entry_with_a_path_and_a_linked_one_without_are_invalid(tmp_path, body, match):
    reg = _bad(tmp_path, f"[[sources]]\n{body}\n")
    with pytest.raises(SourcesFileInvalid, match=match):
        reg.sources("os")


def test_an_unknown_mode_is_invalid(tmp_path):
    reg = _bad(tmp_path, '[[sources]]\nname = "a"\nmode = "moved"\npath = "/x"\n')
    with pytest.raises(SourcesFileInvalid, match="mode 'moved' is not 'linked' or 'copied'"):
        reg.sources("os")


def test_linked_and_copied_sources_live_side_by_side(tmp_path):
    reg = FileRegistry(tmp_path)
    home = tmp_path.resolve()
    # A linked folder around the copy's own path never counts as nesting.
    sources = [
        Source("all", home),
        Source("notes", reg.copy_path("os", "notes"), "copied"),
        Source("labs", reg.copy_path("os", "labs"), "copied"),
    ]
    reg.write_sources("os", sources)
    assert reg.sources("os") == sources
    reg.write_sources("os", sources[::-1])
    assert reg.sources("os") == sources[::-1]
