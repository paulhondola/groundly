"""Which CI jobs a change can affect. A first job in ci.yml runs this, with no install step.

Every path is one of: shared by all jobs, a job's own, checked by `quick`, or a doc nothing
reads. A path that fits none runs everything.
"""

import json
import os
import subprocess

PACKAGES = {
    "cli": "apps/cli",
    "mcp": "apps/mcp",
    "server": "apps/server",
    "client": "packages/client",
    "contracts": "packages/contracts",
    "telemetry": "packages/telemetry",
    "bridge": "services/bridge",
    "rag": "services/rag",
    "sandbox": "services/sandbox",
}
ANY = " ".join(PACKAGES)
RUNS = "tests/runs.py tests/fake_agent.py tests/serving.py"
STUBS = (
    "tests/rag/conftest.py tests/rag/engine_worker.py"
    " tests/rag/stub_fetcher.py tests/rag/stub_worker.py"
)

# Every source file that starts a process or is started as one.
STARTS = " ".join(
    f"{folder}/{name}.py"
    for folder, names in (
        ("apps/cli/src/groundly_cli", "app"),
        ("apps/mcp/src/groundly_mcp", "__main__"),
        (
            "apps/server/src/groundly_server",
            "__main__ infra/bridge infra/rag infra/sandbox infra/supervisor",
        ),
        ("services/bridge/src/groundly_bridge", "__main__ app codex profiles signin"),
        (
            "services/rag/src/groundly_rag",
            (
                "__main__ engines extraction/extract extraction/extract_worker "
                "models/fetch models/store"
            ),
        ),
        ("services/sandbox/src/groundly_sandbox", "__main__ app bubblewrap stub"),
    )
    for name in names.split()
)

# A job to the packages and the other paths it depends on.
JOBS = {
    "py (cli)": (
        ANY,
        (
            "tests/cli tests/fixtures tests/server/bundles.py tests/rag/conftest.py"
            f" tests/rag/test_retrieval.py {RUNS}"
        ),
    ),
    "py (mcp)": (
        "mcp server rag contracts telemetry",
        (
            "tests/relay tests/fixtures tests/server/stub_service.py tests/serving.py"
            " tests/integration/test_agent_calls.py tests/integration/test_run_scope.py"
            " tests/integration/test_topic_map.py"
        ),
    ),
    "py (server)": ("server rag contracts telemetry", "tests/server"),
    "py (client)": ("client contracts", "tests/client"),
    "py (contracts)": ("server rag contracts telemetry", "tests/contracts tests/fixtures"),
    "py (telemetry)": ("telemetry contracts", "tests/telemetry"),
    "py (rag)": (
        "server rag contracts telemetry",
        "tests/rag tests/fixtures tests/presets.py bench/retrieval",
    ),
    "py (sandbox)": ("sandbox contracts telemetry", "tests/sandbox"),
    "py (bridge)": (
        "bridge mcp sandbox contracts telemetry",
        (
            "tests/bridge tests/fake_agent.py tests/serving.py tests/sandbox/service.py"
            " tests/sandbox/stand_in.py"
        ),
    ),
    "workspace": (
        ANY,
        (
            f"bench tests/bench tests/integration tests/e2e tests/security tests/fixtures {RUNS}"
            f" {STUBS} tests/linux_bridge.py tests/bridge/harness.py tests/bridge/test_profiles.py"
            " tests/sandbox/linux.py tests/sandbox/service.py tests/server/__init__.py"
            " tests/server/bundles.py tests/server/fakes.py tests/server/stub_service.py"
            " tests/server/test_handlers.py tests/server/test_scan.py"
            " tests/server/test_history_transfer.py tests/presets.py"
            " tests/server/material_rows.py tests/server/practice_bank.py"
            " tests/server/present_stores.py"
        ),
    ),
    "browser": (
        ANY,
        (
            "apps/ui tests/browser tests/integration tests/fixtures .github/moved-site"
            f" tests/server/bundles.py tests/server/stub_service.py {RUNS}"
        ),
    ),
    "browsers": ("", "apps/ui tests/browser"),
    "install": (
        "",
        (
            "tests/packaging tests/fixtures tooling/build_wheel.py tooling/clean_install.py"
            " tooling/check_release.py .github/workflows/publish.yml LICENSE"
            f" {' '.join(f'{folder}/pyproject.toml' for folder in PACKAGES.values())}"
            f" packages/contracts/src/groundly_contracts/runtime.py {STARTS}"
        ),
    ),
    "ui": ("server contracts", "apps/ui"),
    "macos": (
        ANY,
        (
            "tests/bridge tests/cli tests/e2e tests/integration tests/sandbox tests/fixtures"
            " tests/linux_bridge.py tests/rag/test_engine.py tests/rag/test_retrieval.py"
            " tests/rag/test_granite.py tests/rag/test_mineru.py tests/rag/mineru_worker.py"
            " tests/server/__init__.py tests/server/bundles.py"
            f" tests/rag/real_engine.py tests/presets.py {RUNS} {STUBS}"
            " tests/server/material_rows.py tests/server/practice_bank.py"
            " tests/server/present_stores.py"
        ),
    ),
    "macos-models": (
        ANY,
        (
            "tests/e2e/test_acceptance.py tests/rag/conftest.py tests/rag/test_engine.py"
            " tests/rag/test_granite.py tests/rag/test_mineru.py tests/fixtures"
            " tests/rag/mineru_worker.py tests/rag/real_engine.py tests/presets.py"
            " tests/rag/stub_fetcher.py"
        ),
    ),
    "windows": (
        ANY,
        (
            "tests/rag tests/server tests/client tests/cli tests/integration/test_cache.py"
            f" tests/fixtures tests/presets.py bench/retrieval {RUNS}"
        ),
    ),
    "linux-sandbox": (
        "bridge mcp server rag sandbox contracts telemetry",
        (
            "tests/sandbox tests/e2e tests/fixtures tests/linux_bridge.py"
            f" tests/bridge/test_profiles.py tests/integration/test_runs.py {RUNS} {STUBS}"
            " tests/bridge/test_real_codex.py tests/bridge/codex_provider.py"
            " tests/bridge/harness.py tests/bridge/test_signin.py"
        ),
    ),
}
# The backup-kill tests start whenever `macos` does.
JOBS["macos-kills"] = JOBS["macos"]
# The jobs a tag runs before its upload; the others ran on `main` for that commit.
PUBLISH = {"browsers", "install"}
# Shared by all jobs.
EVERYTHING = (
    ".github/workflows/ci.yml tooling/ci_jobs.py pyproject.toml uv.lock .python-version"
    " tests/__init__.py tests/conftest.py tests/worker.py tests/ids.py"
)
# Read by the checks in `quick`.
QUICK = (
    "docs/v2 docs/agents AGENTS.md CLAUDE.md .claude .servo tests/architecture tooling lefthook.yml"
    " .github/workflows/web.yml .impeccable"
)
# Read by no test.
NOTHING = "docs README.md PRODUCT.md LICENSE"

# A matrix entry of `py` to its source folder and its test folder.
PY = {
    name: (folder, "tests/relay" if name == "mcp" else f"tests/{name}")
    for name, folder in PACKAGES.items()
}


def covers(entries: str, path: str) -> bool:
    """True when `path` is one of the space-separated entries, or lies below one."""
    return any(path == entry or path.startswith(f"{entry}/") for entry in entries.split())


def jobs_for(files: list[str] | None, on_main: bool = False) -> set[str]:
    """The jobs a set of changed files needs. No files, or no comparison, needs all."""
    every = {*JOBS, "quick"}
    if not files:
        return every
    jobs: set[str] = set()
    for path in files:
        if covers(EVERYTHING, path):
            return every
        rows = {
            job
            for job, (packages, paths) in JOBS.items()
            if covers(paths, path) or any(covers(PACKAGES[p], path) for p in packages.split())
        }
        if rows:
            jobs |= {*rows, "quick"}
        elif covers(QUICK, path):
            jobs.add("quick")
        elif not covers(NOTHING, path):
            return every
    # On main anything but a doc runs everything, to catch a wrong table.
    # The Markdown in these two folders ships to students or is test data.
    only_docs = all(
        covers(NOTHING, path)
        or (path.endswith(".md") and not path.startswith(("packages/", "tests/")))
        for path in files
    )
    return jobs if only_docs or not on_main else every


def changed_files(base: str) -> list[str] | None:
    """Every path that differs between `base` and HEAD, a rename at both, or None if Git fails."""
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD"],
        stdout=subprocess.PIPE,  # Git's own error stays in the log
        check=False,
    )
    if diff.returncode:
        return None
    return [name.decode("utf-8", "surrogateescape") for name in diff.stdout.split(b"\0") if name]


def main() -> None:
    """Write the jobs and the `py` matrix to the step's output."""
    if os.environ.get("GITHUB_REF", "").startswith("refs/tags/"):
        files, jobs = [], PUBLISH
    else:
        files = changed_files(os.environ["BASE"])
        jobs = jobs_for(files, on_main=os.environ["GITHUB_EVENT_NAME"] == "push")
    matrix = [
        {"name": name, "src": src, "tests": tests}
        for name, (src, tests) in PY.items()
        if f"py ({name})" in jobs
    ]
    names = sorted({"py" if job.startswith("py (") else job for job in jobs})
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"jobs={json.dumps(names)}\npy={json.dumps(matrix)}\n")
    print("changed:", "unknown" if files is None else ascii(files))
    print("jobs:", ", ".join(sorted(jobs)) or "none")
    if forced := [path for path in files or [] if jobs_for([path]) == {*JOBS, "quick"}]:
        print("everything, because of:", ascii(forced))


if __name__ == "__main__":
    main()
