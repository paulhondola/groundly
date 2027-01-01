"""`python -m groundly_bridge`: the ACP bridge service, spawned by Core on a private loopback
port."""

import os
import time

import uvicorn
from fastapi import FastAPI
from groundly_contracts.runtime import home
from groundly_telemetry.service import private_port

from groundly_bridge.app import create_app


class _Server(uvicorn.Server):
    """Notes when the stop began: the lifespan ends what is under way within a time counted
    from then, and may itself start up to a second later."""

    def handle_exit(self, sig, frame) -> None:
        app = self.config.app
        assert isinstance(app, FastAPI)
        state = app.state
        if state.stopped_at is None:
            state.stopped_at = time.monotonic()
            state.checks.stop()
        super().handle_exit(sig, frame)


def main() -> None:
    token = os.environ.pop("GROUNDLY_BRIDGE_TOKEN")  # the relay never inherits it
    with private_port("groundly-bridge", home() / "traces.db") as sock:
        config = uvicorn.Config(
            create_app(token=token),
            log_level="warning",
            log_config=None,
            # A waiting events request must not use up the time the lifespan needs to end
            # the runs before the lifeline's deadline.
            timeout_graceful_shutdown=1,
            proxy_headers=False,
        )
        _Server(config).run(sockets=[sock])


if __name__ == "__main__":
    main()
