from typing import Protocol

from groundly_contracts.rag import RagSearchRequest, RagSearchResponse


class RagUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "the RAG service isn't answering — run `groundly stop`, then `groundly start`"
        )


class RagFailed(RuntimeError):
    """The RAG service refused or failed a request; the message is the cause it named."""


class IndexNotBuilt(LookupError):
    """The subject exists but its representation has no usable index."""

    def __init__(self, subject: str) -> None:
        super().__init__(
            f"{subject} has no usable index yet — index it with `groundly index {subject}`"
        )


class RagSearcher(Protocol):
    async def search(self, request: RagSearchRequest) -> RagSearchResponse: ...

    async def health(self) -> bool: ...
