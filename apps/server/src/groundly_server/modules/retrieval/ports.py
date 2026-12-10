from typing import Protocol

from groundly_contracts.rag import RagSearchRequest, RagSearchResponse


class RagUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "the RAG service isn't answering — run `groundly stop`, then `groundly start`"
        )


class RagFailed(RuntimeError):
    """The RAG service refused or failed a request; the message is the cause it named."""


class RagSearcher(Protocol):
    async def search(self, request: RagSearchRequest) -> RagSearchResponse: ...

    async def health(self) -> bool: ...
