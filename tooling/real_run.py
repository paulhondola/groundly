"""Run the flows with the student's real Claude, on Linux or macOS, or with their real Codex, on
macOS. It uses their account: run it by hand, never from a test.

    python tooling/real_run.py map write grade stop limit [--agent codex] [--expired]

`limit` prints what the page is told about the agent's limit, and sends no prompt. It starts a Core
of its own in a temporary home on a free port, with no model to download, and stops it at the end.
`--expired`, for Claude on Linux only, first makes the stored login look expired, to see that the
sign-in check renews it before the run starts. With Codex it says before and after the flows whether
Codex is signed in. No value of a sign-in file is printed."""

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import psutil
from fastmcp import Client
from groundly_bridge.codex import codex_profile
from groundly_bridge.profiles import Unavailable
from groundly_bridge.signin import Checks, NotSignedIn
from groundly_contracts.ids import CourseId

FLOWS = ("map", "write", "grade", "stop", "limit")
STUB_WORKER = Path(__file__).resolve().parents[1] / "tests" / "rag" / "stub_worker.py"
NOTES = """# Deadlock

A circular wait is the last of the four conditions for deadlock: each process in the chain holds
a resource that the next process wants, so none of them can continue. The other three are mutual
exclusion, hold and wait, and no preemption.
"""
# Where the sandbox makes them: bubblewrap's lie outside the temporary folder.
RUN_FOLDERS = Path("/var/tmp" if sys.platform == "linux" else tempfile.gettempdir())
REFUSED = "a run asked for an address it may not reach"
FINISHED = ("succeeded", "failed", "interrupted", "cancelled")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _ok(response: httpx.Response) -> dict:
    if response.is_error:
        raise SystemExit(f"{response.request.url.path}: {response.status_code} {response.text}")
    return response.json()


class Core:
    def __init__(self, work: Path) -> None:
        self.home, self.courses = work / "home", work / "courses"
        port = _free_port()
        self.url = f"http://127.0.0.1:{port}"
        self.env = {
            **os.environ,
            "GROUNDLY_HOME": str(self.home),
            "GROUNDLY_PORT": str(port),
            "GROUNDLY_RAG_EMBEDDER": "hash",
            "GROUNDLY_RAG_EXTRACTOR": str(STUB_WORKER),
        }
        self.client = httpx.Client(base_url=self.url, timeout=120, trust_env=False)

    def groundly(self, verb: str) -> int:
        command = str(Path(sys.executable).with_name("groundly"))
        return subprocess.run([command, verb], env=self.env, check=False).returncode

    def job(self, job_id: int) -> dict:
        return _ok(self.client.get(f"/api/jobs/{job_id}"))

    def finished(self, job_id: int) -> dict:
        while (job := self.job(job_id))["state"] not in FINISHED:
            time.sleep(0.5)
        return job

    def tool(self, tool: str, **arguments: object) -> dict:
        """A call by an ordinary local host, without a token."""

        async def call() -> dict:
            async with Client(f"{self.url}/mcp") as mcp:
                content = (await mcp.call_tool(tool, arguments)).structured_content
                assert content is not None, f"{tool} returned no structured content"
                return content

        return asyncio.run(call())

    def prepare(self, flow: str) -> tuple[str, dict]:
        """A subject of its own, as far as `flow` needs it: its name and the run's request."""
        subject = f"real-{flow}"
        folder = self.courses / subject
        folder.mkdir(parents=True)
        (folder / "echo-deadlock.md").write_text(NOTES)  # the stub worker reads an `echo` file
        url = f"/api/subjects/{subject}"
        queued = _ok(self.client.post(f"{url}/index", json={"path": str(folder)}))
        if (job := self.finished(queued["id"]))["state"] != "succeeded":
            raise SystemExit(f"{subject}: indexing {job['state']}: {job['error']}")
        if flow in ("map", "stop"):
            return subject, {"flow": "map"}

        hits = _ok(self.client.get(f"{url}/search", params={"q": "circular wait deadlock"}))["hits"]
        words = hits[0]["text"].split()
        topic = {"title": " ".join(words[:3]), "summary": " ".join(words[:12])}
        topic_id = self.tool("submit_tree", subject=subject, tree=[topic])["topics"][0]["id"]
        if flow == "write":
            return subject, {"flow": "write", "topic_id": CourseId.parse(topic_id).number}

        passage = self.tool("topic", subject=subject, topic_id=topic_id)["sources"][0]
        question = {
            "kind": "open",
            "stem": " ".join(passage["text"].split()[:12]),
            "reference_answer": "A cycle of processes, each waiting for the next one's resource.",
            "handles": [passage["handle"]],
        }
        self.tool("submit_questions", subject=subject, topic_id=topic_id, questions=[question])
        drawn = _ok(self.client.get(f"{url}/test"))
        attempt = {
            "token": "real-run",
            "bank": drawn["bank"],
            "topic_id": None,
            "answers": [
                {"question_id": q["id"], "text": "Each one waits for another."}
                for q in drawn["questions"]
            ],
        }
        _ok(self.client.post(f"{url}/attempts", json=attempt, headers={"Origin": self.url}))
        if not self.tool("answers_to_review", subject=subject)["answers"]:
            raise SystemExit(f"{subject}: no answer awaits review")
        return subject, {"flow": "grade"}


def _run_folders() -> set[str]:
    return {p.name for p in RUN_FOLDERS.glob("groundly-run-*")}


class Renewal:
    """Makes the stored login look expired, then watches whether it is renewed before the run's
    folder appears. Only that order proves the sign-in check renewed it."""

    def __init__(self) -> None:
        config = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
        self.file = Path(config) / ".credentials.json"
        data = json.loads(self.file.read_bytes())
        self.expired = int((time.time() - 60) * 1000)
        data["claudeAiOauth"]["expiresAt"] = self.expired
        before = _run_folders()
        self.file.write_text(json.dumps(data))  # an existing file keeps its mode
        self.first: bool | None = None  # whether the renewal was seen before the folder
        self.over = threading.Event()
        self.thread = threading.Thread(target=self._watch, args=(before,), daemon=True)
        self.thread.start()

    def _renewed(self) -> bool:
        try:
            return json.loads(self.file.read_bytes())["claudeAiOauth"]["expiresAt"] > self.expired
        except (OSError, ValueError, KeyError, TypeError):
            return False  # being written

    def _watch(self, before: set[str]) -> None:
        renewed = False
        while not self.over.is_set():
            # Seen in an earlier look than the folder: within one, the order is unknown.
            if _run_folders() - before:
                self.first = renewed
                return
            renewed = renewed or self._renewed()
            time.sleep(0.002)

    def report(self) -> None:
        self.over.set()
        self.thread.join()
        if self.first is None:
            print("  no run folder appeared")
        print(f"  renewed before the run's folder appeared: {'yes' if self.first else 'no'}")
        print(f"  the stored time moved forward: {'yes' if self._renewed() else 'no'}")


def _under_core(core: Core) -> list[psutil.Process]:
    pid = json.loads((core.home / "start.json").read_text())["pid"]
    return psutil.Process(pid).children(recursive=True)


def _refusals(core: Core) -> int:
    log = core.home / "logs" / "sandbox.log"
    return log.read_text(errors="replace").count(REFUSED) if log.exists() else 0


def _print_logs(core: Core) -> None:
    """The end of each log, before the temporary home takes them with it."""
    for log in sorted((core.home / "logs").glob("*.log")):
        print(f"  --- {log.name}")
        for line in log.read_text(errors="replace").splitlines()[-20:]:
            print(f"  {line}")


def _signed_in() -> str:
    """ "yes", or the sentence a run would be refused with."""
    try:
        launch = codex_profile().resolve(os.environ.get("PATH", os.defpath))
        assert launch.sign_in is not None
        asyncio.run(Checks().check(launch.sign_in))
    except (Unavailable, NotSignedIn) as refused:
        return str(refused)
    return "yes"


def _codex_processes(core: Core) -> list[psutil.Process]:
    """Those that run something of the installed adapter, under Core or cut loose from it."""
    package = str(Path(shutil.which("codex-acp") or "").resolve().parents[1])
    found = []
    for process in psutil.process_iter():
        try:
            if any(part.startswith(package) for part in process.cmdline()):
                found.append(process)
        except psutil.Error:
            pass
    return found


def run(core: Core, flow: str, expired: bool, agent: str = "claude") -> None:
    if flow == "limit":
        usage = _ok(core.client.get(f"/api/runs/agents/{agent}/usage"))
        print(f"limit:\n{json.dumps(usage, indent=2)}")
        return
    subject, request = core.prepare(flow)
    request["agent"] = agent
    print(f"{flow}:")
    renewal = None
    if expired:
        _ok(core.client.get("/api/runs/agents"))  # the sandbox's trial has made its folder
        renewal = Renewal()
    services: list[psutil.Process] = []
    if flow == "stop":  # what stays between runs, so that the rest is the run's own
        _ok(core.client.get("/api/runs/agents"))
        services = _under_core(core)
    refused, folders = _refusals(core), _run_folders()
    started = time.monotonic()
    queued = core.client.post(
        f"/api/subjects/{subject}/runs", json=request, headers={"Origin": core.url}
    )
    if queued.is_error:
        print(f"  refused: {queued.status_code} {queued.json().get('detail')}")
        if renewal:
            renewal.report()
        return
    job_id = queued.json()["id"]

    agents: list[psutil.Process] = []
    if flow == "stop":
        while (job := core.job(job_id))["state"] not in FINISHED:
            steps = (job["run"] or {}).get("steps", [])
            if any(step["state"] == "finished" for step in steps):
                agents = [p for p in _under_core(core) if p not in services]
                _ok(core.client.post(f"/api/jobs/{job_id}/cancel", json={}))
                break
            time.sleep(0.2)
    job = core.finished(job_id)
    steps = ", ".join(f"{s['tool']} {s['state']}" for s in job["run"]["steps"])
    print(f"  state: {job['state']}")
    print(f"  error: {job['error']}")
    print(f"  steps: {steps or 'none'}")
    print(f"  gate writes: {job['run']['gate_writes']}")
    print(f"  seconds: {time.monotonic() - started:.1f}")
    print(f"  an address was refused: {'yes' if _refusals(core) > refused else 'no'}")
    if job["state"] != ("cancelled" if flow == "stop" else "succeeded"):
        _print_logs(core)
    if agent == "codex" and flow != "stop":
        _, alive = psutil.wait_procs(_codex_processes(core), timeout=10)
        print(f"  a process is left: {'yes' if alive else 'no'}")
        print(f"  a run folder is left: {'yes' if _run_folders() - folders else 'no'}")
    if flow == "stop":
        if not agents:
            print("  it ended before it could be cancelled with an agent running")
        _, alive = psutil.wait_procs(agents, timeout=10)
        print(f"  a process is left: {'yes' if alive else 'no'}")
        print(f"  a run folder is left: {'yes' if _run_folders() - folders else 'no'}")
    if renewal:
        renewal.report()


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("flows", nargs="+", choices=FLOWS)
    parser.add_argument("--agent", choices=("claude", "codex"), default="claude")
    parser.add_argument(
        "--expired", action="store_true", help="expire Claude's stored login first, on Linux"
    )
    args = parser.parse_args()
    codex = args.agent == "codex"
    if args.expired and (codex or sys.platform != "linux"):
        sys.exit("--expired is for Claude on Linux only")
    if args.expired and args.flows[0] == "limit":
        sys.exit("--expired needs a run first: put `limit` after another flow")
    if sys.platform not in ("linux", "darwin"):
        sys.exit("real_run.py runs on Linux and macOS only")
    if not codex and not shutil.which("claude"):
        sys.exit("real_run.py needs Claude Code: there is no `claude` on the PATH")

    with tempfile.TemporaryDirectory(prefix="groundly-real-", ignore_cleanup_errors=True) as work:
        core = Core(Path(work))
        if core.groundly("start"):
            sys.exit("Groundly did not start")
        try:
            if codex:
                print(f"signed in: {_signed_in()}")
            for index, flow in enumerate(dict.fromkeys(args.flows)):
                run(core, flow, args.expired and index == 0, args.agent)
            if codex:
                print(f"signed in: {_signed_in()}")
        finally:
            core.groundly("stop")


if __name__ == "__main__":
    main()
