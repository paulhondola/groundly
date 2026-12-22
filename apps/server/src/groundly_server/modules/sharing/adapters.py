"""The zip a bundle is."""

import hashlib
import zipfile
from collections.abc import Mapping
from pathlib import Path

from groundly_server.modules.sharing.domain import (
    BundleFile,
    BundleManifest,
    manifest_bytes,
    material_entry,
)

_CHUNK = 2**20


def _copy(bundle: zipfile.ZipFile, file: BundleFile, path: Path) -> bool:
    """False when the file is not there to read, or is no longer the listed revision. A failure
    to write the bundle raises."""
    try:
        if not path.is_file():  # a pipe left at that name would never finish opening
            return False
        source = path.open("rb")
    except OSError:
        return False
    digest, size = hashlib.sha256(), 0
    with source, bundle.open(material_entry(file), "w", force_zip64=True) as entry:
        while True:
            try:
                # One byte past the listed size is enough to know a file grew.
                chunk = source.read(min(_CHUNK, file.size + 1 - size))
            except OSError:
                return False
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
            entry.write(chunk)
    return (size, digest.hexdigest()) == (file.size, file.sha256)


class ZipBundles:
    def write(
        self,
        target: Path,
        manifest: BundleManifest,
        staging: Path,
        roots: Mapping[str, Path],
    ) -> list[str]:
        failed: list[str] = []
        with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("bundle.json", manifest_bytes(manifest))
            for entry in manifest.entries:
                bundle.write(staging / entry.path, entry.path)
            files = manifest.files if "materials" in manifest.parts else ()
            for file in files:
                root = roots.get(file.source)
                if root is None or not _copy(bundle, file, root / file.relative_path):
                    failed.append(f"{file.source}/{file.relative_path}")
        return failed
