import re
from dataclasses import dataclass
from urllib.parse import quote, unquote

# Strict subject and source ID charset, matching modules.subjects.domain without pulling
# subjects' package API (and mediary) into domain.
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


# Characters one outline reply carries, so an agent can keep it in view: headings, then the
# file names that didn't fit or have no headings. The other 500 hold the reply's other fields.
HEADINGS_BUDGET = 30_000
PATHS_BUDGET = 9_500


class UnknownPath(LookupError):
    def __init__(self, subject: str, path: str) -> None:
        super().__init__(
            f"{subject} has no source, folder or file at {path} — call outline for its files"
        )


class InvalidCitation(ValueError):
    def __init__(self, uri: str) -> None:
        super().__init__(
            f"not a groundly citation uri: {uri!r} — pass the `uri` field of a search result"
        )


@dataclass(frozen=True)
class Citation:
    subject: str
    source: str
    relative_path: str
    page: int | None


def citation_uri(subject: str, source: str, relative_path: str, page: int | None) -> str:
    """groundly://<subject>/<source>/<relative-path>#page=N; no fragment when the hit has no page."""
    uri = f"groundly://{subject}/{source}/{quote(relative_path, safe='/')}"
    return uri if page is None else f"{uri}#page={page}"


def parse_citation_uri(uri: str) -> Citation:
    """Inverse of `citation_uri`: percent-decodes the path once and refuses anything `search`
    could not have produced."""
    base, has_frag, frag = uri.partition("#")
    if not base.startswith("groundly://"):
        raise InvalidCitation(uri)
    subject, sep1, rest = base.removeprefix("groundly://").partition("/")
    source, sep2, raw_path = rest.partition("/")
    if not sep1 or not sep2 or not _NAME.fullmatch(subject) or not _NAME.fullmatch(source):
        raise InvalidCitation(uri)
    try:
        relative_path = unquote(raw_path, errors="strict")
    except UnicodeDecodeError as exc:
        raise InvalidCitation(uri) from exc
    if "\x00" in relative_path or any(p in ("", ".", "..") for p in relative_path.split("/")):
        raise InvalidCitation(uri)
    if not has_frag:
        return Citation(subject, source, relative_path, None)
    if not frag.startswith("page="):
        raise InvalidCitation(uri)
    page_str = frag.removeprefix("page=")
    if not (page_str.isascii() and page_str.isdigit()):
        raise InvalidCitation(uri)
    try:
        page = int(page_str)
    except ValueError as exc:
        # Python bounds the number of digits accepted by int().
        raise InvalidCitation(uri) from exc
    if page < 1:
        raise InvalidCitation(uri)
    return Citation(subject, source, relative_path, page)
