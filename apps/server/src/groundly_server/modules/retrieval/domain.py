from urllib.parse import quote


def citation_uri(subject: str, relative_path: str, page: int | None) -> str:
    """groundly://<subject>/<relative-path>#page=N; no fragment when the hit has no page."""
    uri = f"groundly://{subject}/{quote(relative_path, safe='/')}"
    return uri if page is None else f"{uri}#page={page}"
