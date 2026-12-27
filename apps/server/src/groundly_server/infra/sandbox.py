"""The Sandbox service, as Core supervises it and asks it whether this platform has a sandbox."""

import sys

import httpx
from groundly_contracts.sandbox import SandboxHealth
from groundly_telemetry import inject_headers

from groundly_server.infra.supervisor import ManagedService, Supervisor, WorkerProtocol
from groundly_server.infra.workers import SandboxUnavailable
from groundly_server.settings import Settings

_IDLE_SECONDS = 300
_HEALTH_DEADLINE = 30.0

SANDBOX_PROTOCOL = WorkerProtocol[SandboxHealth](
    name="sandbox",
    token_env="GROUNDLY_SANDBOX_TOKEN",
    parse_health=SandboxHealth.model_validate_json,
    unavailable=SandboxUnavailable,
    crashed=lambda cause: SandboxUnavailable(f"the sandbox service isn't answering ({cause})"),
    start_failed=lambda cause, log: SandboxUnavailable(
        f"the sandbox service isn't answering ({cause}) — see {log}"
    ),
    busy=lambda _work: SandboxUnavailable("the sandbox service is working"),
)


def sandbox_supervisor(settings: Settings) -> Supervisor[SandboxHealth]:
    return Supervisor(
        protocol=SANDBOX_PROTOCOL,
        argv=[sys.executable, "-P", "-m", "groundly_sandbox"],
        env={"GROUNDLY_HOME": str(settings.home)},
        log_path=settings.home / "logs" / "sandbox.log",
        idle_seconds=_IDLE_SECONDS,
    )


class HttpSandbox:
    def __init__(self, service: ManagedService) -> None:
        self._service = service

    async def support(self) -> tuple[bool, str | None, str | None]:
        try:
            async with self._service.use("checking the sandbox") as client:
                response = await client.get(
                    "/health", headers=inject_headers({}), timeout=_HEALTH_DEADLINE
                )
            response.raise_for_status()
            support = SandboxHealth.model_validate_json(response.content).support
        except (httpx.HTTPError, ValueError):
            raise SandboxUnavailable() from None
        return support.supported, support.cause, support.install_command
