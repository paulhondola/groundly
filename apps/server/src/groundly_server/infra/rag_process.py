"""The RAG service as Core's child process: spawned on a private loopback port with a fresh
token, killed with Core. Idle exit, crash restart and unload belong to the Phase 4 supervisor."""

import asyncio
import os
import secrets
import signal
import socket
import subprocess
import sys
from pathlib import Path

import httpx


def _free_port() -> int:
    # ponytail: port race; Phase 4's supervisor hands the port back from the child
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def worker_client(port: int, token: str) -> httpx.AsyncClient:
    """trust_env=False: a proxy from the environment must never see the token, the paths or
    the queries."""
    return httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
        trust_env=False,
    )


class RagProcess:
    def __init__(self, home: Path) -> None:
        self._home = home
        self._proc: subprocess.Popen[bytes] | None = None

    async def start(self) -> httpx.AsyncClient:
        port, token = _free_port(), secrets.token_urlsafe(32)
        log_path = self._home / "logs" / "rag.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = {
            **os.environ,
            "GROUNDLY_RAG_PORT": str(port),
            "GROUNDLY_RAG_TOKEN": token,  # environment, never argv
            "GROUNDLY_HOME": str(self._home),
        }
        with open(log_path, "ab") as log:  # noqa: ASYNC230 - once per Core start
            self._proc = subprocess.Popen(  # noqa: ASYNC220 - Popen returns at once
                [sys.executable, "-m", "groundly_rag"],
                env=env,
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        client = worker_client(port, token)
        for _ in range(300):  # 60 s
            if self._proc.poll() is not None:
                break
            try:
                if (await client.get("/health", timeout=2)).status_code == 200:
                    return client
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
        await client.aclose()
        await self.stop()
        raise RuntimeError(f"the RAG service did not start — see {log_path}")

    async def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        proc.send_signal(signal.SIGTERM)
        try:
            await asyncio.to_thread(proc.wait, 5)
        except subprocess.TimeoutExpired:
            # The service leads its own process group: this also reaps its extraction worker.
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            await asyncio.to_thread(proc.wait)
