"""Key and credentials files, known by name alone: RAG never indexes one and Core never backs one
up. Stdlib-only: the extraction worker imports this at load."""

from pathlib import PurePosixPath

SECRET_SUFFIXES = {".key", ".pem", ".env"}
SECRET_NAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}


def is_key_file(name: str) -> bool:
    """`name` is a file's name or relative path; the suffix counts in any case, a whole name
    only exactly."""
    path = PurePosixPath(name)
    return path.suffix.lower() in SECRET_SUFFIXES or path.name in SECRET_NAMES
