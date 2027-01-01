"""Reading a bundle from a stranger: every zip fault is refused before a byte is written, and an
entry is never read past what the manifest declares."""

import dataclasses
import hashlib
import json
import shutil
import stat
import struct
import warnings
import zipfile
from collections import namedtuple
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from groundly_server.modules.sharing import (
    DATA_ENTRIES,
    MAX_DIRECTORY_BYTES,
    MAX_ENTRIES,
    MAX_MANIFEST_BYTES,
    PARTS,
    SPARE_BYTES,
    BundleFile,
    BundleNotFound,
    InvalidBundle,
    adapters,
    expected_entries,
    read_manifest,
)
from groundly_server.modules.sharing.adapters import ZipBundles

from tests.server.bundles import (
    FILE,
    PATH,
    SHA,
    SOURCE,
    named_pipe,
    needs_pipes,
    sound_bundle,
    write_bundle,
)

PASSAGES = "index/passages.jsonl"
ENTRIES = [name for part in PARTS for name in DATA_ENTRIES.get(part, ())]


def _never() -> bool:
    return False


def _content(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist() if name != "bundle.json"}


def _extract(path: Path, tmp_path: Path, stop=_never, progress=lambda _done, _total: None) -> Path:
    out = tmp_path / "out"
    manifest = ZipBundles().manifest(path)
    ZipBundles().extract(path, manifest, out / "data", out / "materials", stop, progress)
    return out


def _files(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if not p.is_dir())


def _refused(path: Path, tmp_path: Path, match: str | None = None) -> None:
    with pytest.raises(InvalidBundle, match=match):
        _extract(path, tmp_path)
    assert _files(tmp_path / "out") == []


def test_a_sound_bundle_is_extracted_entry_by_entry(tmp_path):
    path = sound_bundle(tmp_path)
    out = _extract(path, tmp_path)
    assert _files(out / "materials") == [f"{SOURCE}/{PATH}"]
    assert (out / "materials" / SOURCE / PATH).read_bytes() == FILE
    assert _files(out / "data") == sorted(ENTRIES)
    manifest = ZipBundles().manifest(path)
    for name, (digest, size) in expected_entries(manifest).items():
        target = out / name if name.startswith("materials/") else out / "data" / name
        content = target.read_bytes()
        assert (hashlib.sha256(content).hexdigest(), len(content)) == (digest, size), name


def _rebuild(tmp_path: Path, drop=(), add=(), rename=None, manifest=None) -> Path:
    """The sound bundle with entries dropped, added as (name or ZipInfo, content) or renamed."""
    sound = sound_bundle(tmp_path)
    content = _content(sound)
    with zipfile.ZipFile(sound) as bundle:
        head = read_manifest(bundle.read("bundle.json"))
    for name in drop:
        del content[name]
    if rename:
        content[rename[1]] = content.pop(rename[0])

    def extra(bundle: zipfile.ZipFile) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # a repeated name warns
            for info, body in add:
                bundle.writestr(info, body)

    return write_bundle(tmp_path / "bad.groundly", manifest or head, content, extra)


def _symlink(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info


def _encrypted(tmp_path: Path) -> Path:
    """The sound bundle with the encryption bit set on its last directory record."""
    path = sound_bundle(tmp_path)
    raw = bytearray(path.read_bytes())
    at = raw.rfind(b"PK\x01\x02")
    raw[at + 8] |= 1
    path.write_bytes(bytes(raw))
    return path


def _sound_passages(tmp_path: Path) -> bytes:
    """The entry's own bytes, so only the fault under test can refuse the bundle."""
    return _content(sound_bundle(tmp_path))[PASSAGES]


def _linked(tmp_path: Path) -> Path:
    body = _sound_passages(tmp_path)
    return _rebuild(tmp_path, drop=[PASSAGES], add=[(_symlink(PASSAGES), body)])


def _twice(tmp_path: Path) -> Path:
    return _rebuild(tmp_path, add=[(PASSAGES, _sound_passages(tmp_path))])


def _unlisted(name: str, body: bytes = b"x"):
    return lambda t: _rebuild(t, add=[(name, body)]), "is not in bundle.json"


# Each fault with the cause that names it: another guard's refusal is not this one's.
FAULTS = {
    "escaping": _unlisted("../x"),
    "absolute": _unlisted("/tmp/x"),
    "backslash": _unlisted("index\\x"),
    "symlink": (_linked, "is a link or a special file"),
    "twice": (_twice, "appears twice"),
    "unlisted": _unlisted("map/extra.jsonl"),
    "absent": (lambda t: _rebuild(t, drop=[PASSAGES]), "is missing from the zip"),
    "larger than declared": (
        lambda t: _rebuild(t, drop=[PASSAGES], add=[(PASSAGES, b"x" * 100_000)]),
        "is not the size bundle.json declares",
    ),
    "encrypted": (_encrypted, "is encrypted"),
    "outside": _unlisted("notes.txt"),
    "beside materials": _unlisted("materials.txt"),
    "a folder entry": (
        lambda t: _rebuild(t, add=[("materials/", b"")]),
        "is a link or a special file",
    ),
}


@pytest.mark.parametrize("fault", list(FAULTS))
def test_a_zip_fault_is_refused_before_anything_is_written(tmp_path, fault):
    spoil, cause = FAULTS[fault]
    _refused(spoil(tmp_path), tmp_path, cause)


def test_too_many_entries_are_refused(tmp_path):
    many = [(f"index/{n}", b"") for n in range(MAX_ENTRIES)]
    path = _rebuild(tmp_path, add=many)
    _refused(path, tmp_path, "entries")


def test_a_zip_without_a_manifest_is_refused(tmp_path):
    path = tmp_path / "x.groundly"
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("notes.txt", "x")
    with pytest.raises(InvalidBundle, match="bundle.json"):
        ZipBundles().manifest(path)


def test_a_manifest_over_the_limit_is_refused(tmp_path):
    path = tmp_path / "x.groundly"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("bundle.json", b" " * (MAX_MANIFEST_BYTES + 1))
    with pytest.raises(InvalidBundle, match="64 MiB"):
        ZipBundles().manifest(path)


def test_a_file_that_is_not_a_zip_is_refused(tmp_path):
    path = tmp_path / "x.groundly"
    path.write_bytes(b"not a zip" * 100)
    with pytest.raises(InvalidBundle, match="not a bundle"):
        ZipBundles().manifest(path)


def test_the_path_must_be_an_absolute_path_of_a_file(tmp_path):
    with pytest.raises(BundleNotFound, match="nope"):
        ZipBundles().manifest(tmp_path / "nope.groundly")
    with pytest.raises(InvalidBundle, match="absolute"):
        ZipBundles().manifest(Path("apd.groundly"))
    with pytest.raises(InvalidBundle, match="not a file"):
        ZipBundles().manifest(tmp_path)
    with pytest.raises(InvalidBundle, match="not the path"):
        ZipBundles().manifest(tmp_path / "a\0b")


@needs_pipes
def test_a_named_pipe_in_place_of_a_bundle_is_refused(tmp_path):
    path = tmp_path / "apd.groundly"
    with named_pipe(path) as waited, pytest.raises(InvalidBundle, match="not a file"):
        ZipBundles().manifest(path)
    assert not waited.is_set()


_End = namedtuple("_End", "entries size offset")


def _end(raw: bytes) -> tuple[int, _End]:
    at = raw.rfind(b"PK\x05\x06")
    fields = struct.unpack("<4s4H2LH", raw[at : at + 22])
    return at, _End(fields[4], fields[5], fields[6])


def _declare(tmp_path: Path, *, zip64: bool, entries: int | None = None, size: int | None = None):
    """The sound bundle whose end record claims `entries` or a directory of `size` bytes."""
    path = sound_bundle(tmp_path)
    raw = path.read_bytes()
    at, end = _end(raw)
    entries = end.entries if entries is None else entries
    size = end.size if size is None else size
    tail = b""
    if zip64:
        tail += struct.pack(
            "<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, entries, entries, size, end.offset
        )
        tail += struct.pack("<4sLQL", b"PK\x06\x07", 0, at, 1)
        tail += struct.pack(
            "<4s4H2LH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0
        )
    else:
        tail += struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, entries, entries, size, end.offset, 0)
    path.write_bytes(raw[:at] + tail)
    return path


def test_the_zip64_form_of_a_sound_bundle_is_read(tmp_path):
    assert ZipBundles().manifest(_declare(tmp_path, zip64=True)).subject == "apd"


@pytest.mark.parametrize(
    "declared",
    [
        {"zip64": False, "size": MAX_DIRECTORY_BYTES + 1},
        {"zip64": True, "entries": MAX_ENTRIES + 1},
        {"zip64": True, "size": MAX_DIRECTORY_BYTES + 1},
    ],
    ids=["plain directory", "zip64 entries", "zip64 directory"],
)
def test_an_oversized_end_record_is_refused_before_the_directory_is_loaded(
    tmp_path, monkeypatch, declared
):
    path = _declare(tmp_path, **declared)

    def never(*args, **kwargs):
        pytest.fail("the directory was loaded")

    monkeypatch.setattr(zipfile, "ZipFile", never)
    with pytest.raises(InvalidBundle, match="too large"):
        ZipBundles().manifest(path)


def test_an_entry_the_directory_understates_is_refused(tmp_path):
    path = sound_bundle(tmp_path)
    manifest = ZipBundles().manifest(path)
    size = expected_entries(manifest)[PASSAGES][1]
    longer = _rebuild(tmp_path, drop=[PASSAGES], add=[(PASSAGES, _content(path)[PASSAGES] * 2)])
    raw = bytearray(longer.read_bytes())
    name = raw.rfind(PASSAGES.encode())  # its directory record
    record = raw.rfind(b"PK\x01\x02", 0, name)
    raw[record + 24 : record + 28] = struct.pack("<L", size)
    longer.write_bytes(bytes(raw))
    with pytest.raises(InvalidBundle):
        _extract(longer, tmp_path)
    assert not (tmp_path / "out/data" / PASSAGES).exists()


def test_a_wrong_digest_is_refused(tmp_path):
    body = _content(sound_bundle(tmp_path))[PASSAGES]
    path = _rebuild(tmp_path, drop=[PASSAGES], add=[(PASSAGES, body[:-1] + b"!")])
    with pytest.raises(InvalidBundle, match="digest"):
        _extract(path, tmp_path)
    assert not (tmp_path / "out/data" / PASSAGES).exists()


def test_a_long_path_with_a_wrong_digest_is_cut(tmp_path):
    long = "/".join(["n" * 200] * 3)
    manifest = ZipBundles().manifest(sound_bundle(tmp_path))
    manifest = dataclasses.replace(manifest, files=(BundleFile(SOURCE, long, SHA, len(FILE), 3),))
    data = _content(tmp_path / "apd.groundly")
    del data[f"materials/{SOURCE}/{PATH}"]
    data[f"materials/{SOURCE}/{long}"] = FILE[:-1] + b"!"
    path = write_bundle(tmp_path / "long.groundly", manifest, data)
    with pytest.raises(InvalidBundle, match="has the wrong size or digest") as refused:
        _extract(path, tmp_path)
    assert len(str(refused.value)) < 500


def test_a_groundly_1_bundle_is_refused_by_name(tmp_path):
    path = tmp_path / "old.groundly"
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("manifest.json", "{}")
        bundle.writestr("store.db", b"")
    with pytest.raises(InvalidBundle) as refused:
        ZipBundles().manifest(path)
    assert str(refused.value) == "made by Groundly 1 — index its files again instead"


def test_sizes_beyond_the_free_space_are_refused(tmp_path, monkeypatch):
    path = sound_bundle(tmp_path)
    total = sum(size for _, size in expected_entries(ZipBundles().manifest(path)).values())
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage(0, 0, total + SPARE_BYTES - 1))
    _refused(path, tmp_path, "free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage(0, 0, total + SPARE_BYTES))
    assert _files(_extract(path, tmp_path) / "materials")


@pytest.mark.parametrize("planted", ["data/index/vectors.f32", "data/index", "data"])
def test_extraction_never_follows_a_link_already_in_staging(tmp_path, planted):
    outside = tmp_path / "outside"
    if planted.endswith(".f32"):
        outside.write_bytes(b"mine")
    else:
        outside.mkdir()
    link = tmp_path / "out" / planted
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside)
    with pytest.raises(InvalidBundle):
        _extract(sound_bundle(tmp_path), tmp_path)
    if outside.is_file():
        assert outside.read_bytes() == b"mine"
    else:
        assert list(outside.iterdir()) == []


def test_the_progress_of_an_extraction_never_falls_and_ends_at_the_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(adapters, "_CHUNK", 7)  # several steps within one entry
    path, seen = sound_bundle(tmp_path), []
    _extract(path, tmp_path, progress=lambda *step: seen.append(step))
    total = sum(size for _, size in expected_entries(ZipBundles().manifest(path)).values())
    assert {whole for _, whole in seen} == {total}
    done = [read for read, _ in seen]
    assert done == sorted(done) and (done[0], done[-1]) == (0, total)
    assert len(done) > len(expected_entries(ZipBundles().manifest(path))) + 1


def test_a_cancel_between_entries_stops_the_extraction(tmp_path):
    asked = []

    def stop() -> bool:
        asked.append(1)
        return len(asked) > 1

    out = _extract(sound_bundle(tmp_path), tmp_path, stop)
    assert len(_files(out)) == 1


# A drive is any one character before a colon; names with one are legal everywhere else.
_DRIVES = [
    "D:/evil.pdf",
    "D:evil.pdf",
    "C:evil.pdf",
    "unit/D:evil.pdf",
    "A: notes.pdf",
    "1: intro.pdf",
]


@pytest.mark.parametrize("name", _DRIVES)
def test_a_windows_drive_segment_would_not_stay_where_it_belongs(name):
    assert not adapters._stays(PureWindowsPath("C:/staging/lectures"), name)
    assert adapters._stays(PurePosixPath("/staging/lectures"), name)


@pytest.mark.parametrize("name", ["unit1/processes.pdf", "Week 1: intro.pdf"])
def test_an_ordinary_name_stays_on_both_kinds_of_path(name):
    assert adapters._stays(PureWindowsPath("C:/staging"), name)
    assert adapters._stays(PurePosixPath("/staging"), name)


def test_a_name_that_leaves_its_folder_is_refused_before_anything_is_made(tmp_path, monkeypatch):
    """Extraction as Windows would join the manifest's names."""
    stays = adapters._stays
    monkeypatch.setattr(adapters, "_stays", lambda _, name: stays(PureWindowsPath("C:/s"), name))
    base = tmp_path / "out/materials"
    with pytest.raises(InvalidBundle, match="outside its folder"):
        adapters._new_file(base, "lectures/D:evil.pdf")
    assert not (tmp_path / "out").exists()


def test_a_long_entry_name_is_cut_and_the_cause_stays(tmp_path):
    path = _rebuild(tmp_path, add=[("k" * 60_000, b"x")])
    with pytest.raises(InvalidBundle) as refused:
        _extract(path, tmp_path)
    message = str(refused.value)
    assert "is not in bundle.json" in message and len(message) < 600, message[:600]


def _progress_zip(tmp_path: Path) -> Path:
    """Without the index part, which only a backup's list may leave out beside a map."""
    return sound_bundle(tmp_path, parts=("materials", "map", "questions", "progress"))


def _missing_zip(tmp_path: Path) -> Path:
    path = sound_bundle(tmp_path)
    with zipfile.ZipFile(path) as bundle:
        listed = json.loads(bundle.read("bundle.json"))
    listed["files"][0] |= {"indexed": False, "missing": "gone"}
    bad = tmp_path / "missing.groundly"
    with zipfile.ZipFile(bad, "w") as bundle:
        bundle.writestr("bundle.json", json.dumps(listed))
    return bad


def _folder(name: str):
    def make(tmp_path: Path) -> Path:
        folder = tmp_path / "backup"
        folder.mkdir()
        (folder / name).write_text("{}")
        return folder

    return make


@pytest.mark.parametrize(
    "backup",
    [_progress_zip, _missing_zip, _folder("groundly-backup.json"), _folder("bundle.json")],
    ids=["history part", "missing file", "backup folder", "course folder"],
)
def test_import_refuses_a_backup(tmp_path, backup):
    with pytest.raises(InvalidBundle) as refused:
        ZipBundles().manifest(backup(tmp_path))
    assert str(refused.value) == (
        "this is a backup, not a bundle — only `groundly restore <folder>` takes it"
    )


def test_another_folder_is_not_a_file(tmp_path):
    with pytest.raises(InvalidBundle, match="is not a file"):
        ZipBundles().manifest(tmp_path)
