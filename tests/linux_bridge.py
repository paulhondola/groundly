"""`python tests/linux_bridge.py`: the ACP bridge as Core starts it, with one test profile, the
fake agent as `claude`. Not a test.

FAKE_ADAPTER_PACKAGE names the adapter's npm package, the one folder of the agent's own that the
profile opens."""

import os
from functools import partial
from pathlib import Path

from groundly_bridge import __main__ as service
from groundly_bridge.profiles import Launch, Profile, _relay_reads


def _resolve(_path: str) -> Launch:
    package = Path(os.environ["FAKE_ADAPTER_PACKAGE"])
    return Launch((str(package / "dist" / "index.js"),), {}, (str(package), *_relay_reads()), ())


if __name__ == "__main__":
    service.create_app = partial(
        service.create_app,
        profiles=[Profile("claude", "Fake Claude", True, {}, _resolve)],
    )
    service.main()
