"""Refuses to publish unless the tag names this commit's version and the commit is on `main`.

`publish.yml` runs this from the repository's root, with no install step.
"""

import os
import subprocess
import sys
import tomllib
from pathlib import Path


def main() -> None:
    tag = os.environ["GITHUB_REF_NAME"]
    version = tomllib.loads(Path("pyproject.toml").read_text("utf-8"))["project"]["version"]
    if tag != f"v{version}":
        sys.exit(f"the tag is {tag}, but this commit's version is {version}")
    # Any failure refuses, a missing `origin/main` included: doubt never publishes.
    # The full name, because Git would take a tag named `origin/main` first.
    if subprocess.run(
        ["git", "merge-base", "--is-ancestor", "HEAD", "refs/remotes/origin/main"], check=False
    ).returncode:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip()
        sys.exit(f"commit {head} is not on main")


if __name__ == "__main__":
    main()
