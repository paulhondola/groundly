"""What an engine's page function raises, and how it knows a failure of the GPU.

A module of its own: the extraction worker runs as `__main__`, so classes defined there would
exist twice. Imports no model library."""


class PageFailed(Exception):
    """A page the engine didn't finish: it fails its file."""

    def __init__(self, page: int, cause: str) -> None:
        super().__init__(f"page {page}: {cause}")


class EngineUnavailable(Exception):
    """The computer's fault, not the file's; str() is the cause."""


def gpu_failed(error: BaseException) -> bool:
    """Whether the GPU is behind `error`: libraries wrap what a model raises, so the whole chain
    of causes and contexts is searched."""
    seen: set[int] = set()
    waiting: list[BaseException | None] = [error]
    while waiting:
        found = waiting.pop()
        if found is None or id(found) in seen:
            continue
        seen.add(id(found))
        text = str(found).casefold()
        if "[metal" in text or "cuda" in text or type(found).__name__ == "OutOfMemoryError":
            return True
        waiting += [found.__cause__, found.__context__]
    return False
