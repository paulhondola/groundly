"""`python -m groundly_sandbox`: the Sandbox service, spawned by Core on a private loopback
port."""

import os

import uvicorn
from groundly_contracts.runtime import home
from groundly_telemetry.service import private_port

from groundly_sandbox.app import create_app


def main() -> None:
    token = os.environ.pop("GROUNDLY_SANDBOX_TOKEN")
    root = home()
    with private_port("groundly-sandbox", root / "traces.db") as sock:
        config = uvicorn.Config(
            create_app(token=token, closed=[root]),
            log_level="warning",
            log_config=None,
            # A waiting stdout request must not use up the time the lifespan needs to end
            # the sandboxes before the lifeline's deadline.
            timeout_graceful_shutdown=1,
            proxy_headers=False,
        )
        uvicorn.Server(config).run(sockets=[sock])


if __name__ == "__main__":
    main()
