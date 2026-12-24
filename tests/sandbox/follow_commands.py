"""CI's check that the page's commands work: ask the real Sandbox service why it has no sandbox,
run each command it gives, and ask the same service again. Not a test.

    python -m tests.sandbox.follow_commands [--expect-profile]

It runs `sudo`, so it is for a throwaway computer."""

import argparse
import os
import subprocess
import sys
import tempfile
import time

import httpx
from groundly_contracts.sandbox import SandboxHealth, SandboxSupport

_ROUNDS = 3  # at most: bubblewrap, then its profile
_AGAIN = 5.5  # the service tries again after 5 s


def main() -> None:
    arguments = argparse.ArgumentParser()
    arguments.add_argument("--expect-profile", action="store_true")
    expect_profile = arguments.parse_args().expect_profile

    profile = False
    with tempfile.TemporaryDirectory() as home:
        env = os.environ | {"GROUNDLY_HOME": home, "GROUNDLY_SANDBOX_TOKEN": "t"}
        service = subprocess.Popen(
            [sys.executable, "-m", "groundly_sandbox"],
            env=env,
            stdin=subprocess.PIPE,  # its lifeline: the service ends when this closes
            stdout=subprocess.PIPE,
        )
        try:
            assert service.stdout
            url = f"http://127.0.0.1:{int(service.stdout.readline())}"
            headers = {"Authorization": "Bearer t"}
            with httpx.Client(base_url=url, headers=headers, timeout=60, trust_env=False) as client:

                def ask() -> SandboxSupport:
                    response = client.get("/health").raise_for_status()
                    return SandboxHealth.model_validate_json(response.content).support

                support = ask()
                for _ in range(_ROUNDS):
                    if support.supported or not support.install_command:
                        break
                    print(f"{support.cause}\n$ {support.install_command}", flush=True)
                    profile = profile or "apparmor-profiles" in support.install_command
                    subprocess.run(["sh", "-c", support.install_command], check=True)
                    time.sleep(_AGAIN)
                    support = ask()
        finally:
            service.terminate()
            service.wait()

    print("supported" if support.supported else f"not supported: {support.cause}")
    if not support.supported:
        sys.exit(1)
    if expect_profile and not profile:
        sys.exit("expected Ubuntu's profile to be what was missing")


if __name__ == "__main__":
    main()
