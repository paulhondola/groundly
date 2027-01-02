"""Shared worker error types, pure exceptions reachable by modules and hosts."""

from pathlib import Path

_DEFAULT_UNAVAILABLE = (
    "the RAG service isn't answering — run `groundly stop`, then `groundly start`"
)


class RagUnavailable(RuntimeError):
    def __init__(self, message: str = _DEFAULT_UNAVAILABLE) -> None:
        super().__init__(message)


class RagCrashed(RagUnavailable):
    """The RAG service stopped unexpectedly while running."""

    def __init__(self, cause: str) -> None:
        super().__init__(f"the RAG service stopped unexpectedly ({cause}) — try again")
        self.cause = cause


class RagStartFailed(RagUnavailable):
    """The RAG service failed to start and report ready."""

    def __init__(self, cause: str, log_path: Path) -> None:
        super().__init__(f"the RAG service did not start ({cause}) — see {log_path}")
        self.cause = cause
        self.log_path = log_path


class WorkerBusy(RuntimeError):
    """The worker refused to unload because work is still running."""

    def __init__(self, work: list[str]) -> None:
        super().__init__(f"RAG is working ({', '.join(work)}) — try again when it has finished")
        self.work = list(work)


class RagFailed(RuntimeError):
    """The RAG service refused or failed a request; the message is the cause it named."""


class ModelRefused(RuntimeError):
    """The optional model can't run here; the message is the service's cause."""


class UnknownModel(ValueError):
    """The RAG service offers no optional model of this name; the message, which names the ones
    it offers, is the service's."""


class RagTimedOut(RagFailed):
    """The RAG service gave no answer within the request's own limit."""


class IndexRefused(RagFailed):
    """The RAG service can't open this index: a newer Groundly wrote it, or it isn't the one its
    folder names."""


class UnknownProfile(ValueError):
    """The RAG service has no retrieval profile of the requested name; the message, which names
    the ones it has, is the service's."""


class IndexNotBuilt(LookupError):
    """The subject exists but its representation has no usable index."""

    def __init__(self, subject: str) -> None:
        super().__init__(
            f"{subject} has no usable index yet — index it with `groundly index {subject}`"
        )


class BridgeUnavailable(RuntimeError):
    def __init__(self, message: str = "the agent bridge isn't answering") -> None:
        super().__init__(message)


class SandboxUnavailable(RuntimeError):
    def __init__(self, message: str = "the sandbox service isn't answering") -> None:
        super().__init__(message)
