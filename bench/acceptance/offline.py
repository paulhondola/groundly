"""Acceptance item 5: offline verification under sandbox-exec with a witness proxy."""

import argparse
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from groundly_client import Client

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_CORPUS = ROOT / "tests" / "fixtures" / "corpus"

SANDBOX_PROFILE = """\
(version 1)(allow default)
(deny network-outbound)
(allow network-outbound (remote ip "localhost:*") (remote unix-socket))
(deny network-outbound (literal "/private/var/run/mDNSResponder"))
"""

FINISHED_STATES = ("succeeded", "failed", "interrupted", "cancelled")


class _WitnessServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        self.recorded: list[str] = []
        self._lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _WitnessHandler)

    def record(self, target: str) -> None:
        with self._lock:
            self.recorded.append(target)


class _WitnessHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def _deny(self, target: str) -> None:
        assert isinstance(self.server, _WitnessServer)
        self.server.record(target)
        self.send_error(403, "Offline witness proxy refuses external requests")

    def do_CONNECT(self) -> None:
        self._deny(self.path)

    def _reject_http(self) -> None:
        self._deny(f"{self.command} {self.path}")

    do_GET = _reject_http
    do_POST = _reject_http
    do_HEAD = _reject_http
    do_PUT = _reject_http
    do_DELETE = _reject_http


def _groundly_bin() -> str:
    candidate = Path(sys.executable).parent / "groundly"
    if candidate.is_file():
        return str(candidate)
    found = shutil.which("groundly")
    if found:
        return found
    raise RuntimeError("could not locate `groundly` executable in the active environment")


def _step(label: str) -> None:
    print(f"[offline] {label} ... ", end="", flush=True)


def _ok(detail: str = "") -> None:
    suffix = f" ({detail})" if detail else ""
    print(f"ok{suffix}", flush=True)


def _fail(detail: str) -> None:
    print(f"FAIL: {detail}", flush=True)
    raise SystemExit(1)


def _run_cmd(argv: list[str], env: dict[str, str], *, check_zero: bool = True) -> str:
    res = subprocess.run(argv, env=env, capture_output=True, text=True, check=False)
    if check_zero and res.returncode != 0:
        msg = res.stderr.strip() or res.stdout.strip() or f"exit {res.returncode}"
        _fail(f"{' '.join(argv)}: {msg}")
    return res.stdout


def _wait_job(client: Client, job_id: int, timeout: float = 600.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.job(job_id)
        if job.state in FINISHED_STATES:
            return job
        time.sleep(0.2)
    _fail(f"job {job_id} did not finish within {timeout} s")
    raise AssertionError("unreachable")


@contextlib.contextmanager
def _witness_proxy() -> Iterator[_WitnessServer]:
    server = _WitnessServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _verify_offline_cycle(
    *,
    groundly: str,
    sandbox_cmd: list[str],
    sandbox_env: dict[str, str],
    corpus_dir: Path,
    subject: str,
    label: str,
) -> None:
    _step(f"{label}: start under sandbox-exec")
    _run_cmd([*sandbox_cmd, groundly, "start"], sandbox_env)
    _ok()

    client = Client()

    _step(f"{label}: index fixture set (including scan)")
    job = _wait_job(client, client.index(subject, corpus_dir).id)
    if job.state != "succeeded":
        _fail(f"index failed: {job.error or job.reason}")
    indexed_paths = sorted(f.relative_path for f in job.items if f.status == "indexed")
    expected_paths = [
        "Labs/README.md",
        "Labs/scan-clock.png",
        "Lectures/01-processes.pdf",
        "Lectures/02-memory.pdf",
    ]
    if indexed_paths != expected_paths:
        _fail(f"indexed paths {indexed_paths} != {expected_paths}")
    _ok(f"{len(indexed_paths)} files")

    _step(f"{label}: search with reranking (PDF + scan)")
    pdf_hits = client.search(subject, "circular wait deadlock conditions", k=8, rerank=True).hits
    if not pdf_hits or not pdf_hits[0].uri.startswith(
        f"groundly://{subject}/corpus/Lectures/01-processes.pdf#page=3"
    ):
        _fail(f"unexpected PDF search top hit: {pdf_hits[:1]}")
    scan_hits = client.search(subject, "clock algorithm LRU", k=8, rerank=True).hits
    if not any("Labs/scan-clock.png" in h.uri for h in scan_hits):
        _fail(f"scan-clock.png missing from scan search hits: {[h.uri for h in scan_hits]}")
    _ok()

    _step(f"{label}: read a page")
    page = client.page(pdf_hits[0].uri)
    if not page.chunks or pdf_hits[0].text not in [c.text for c in page.chunks]:
        _fail(f"get_page did not return cited passage for {pdf_hits[0].uri}")
    _ok(f"{len(page.chunks)} chunks")

    _step(f"{label}: unload models")
    _run_cmd([groundly, "models", "unload"], sandbox_env)
    st = client.status()
    if st.rag.state != "stopped":
        _fail(f"expected RAG stopped after unload, got {st.rag.state}")
    _ok()


def run_offline(*, engine: str) -> None:
    groundly = _groundly_bin()
    if sys.platform != "darwin":
        _fail("offline acceptance requires macOS `sandbox-exec`")
    if shutil.which("sandbox-exec") is None:
        _fail("`sandbox-exec` not found in PATH")

    prev_home = os.environ.get("GROUNDLY_HOME")
    with tempfile.TemporaryDirectory(prefix=f"groundly-offline-{engine}-") as tmp_str:
        tmp = Path(tmp_str)
        home = tmp / "home"
        home.mkdir()
        os.environ["GROUNDLY_HOME"] = str(home)

        corpus_dir = tmp / "corpus"
        shutil.copytree(FIXTURE_CORPUS, corpus_dir, ignore=shutil.ignore_patterns("expected.json"))
        profile_path = tmp / "offline.sb"
        profile_path.write_text(SANDBOX_PROFILE, encoding="utf-8")

        base_env = dict(os.environ)
        base_env["GROUNDLY_HOME"] = str(home)
        base_env.pop("GROUNDLY_MODELS_DIR", None)
        base_env.pop("GROUNDLY_RAG_EMBEDDER", None)
        if engine == "torch":
            base_env["GROUNDLY_RAG_ENGINE"] = "torch"
        else:
            base_env.pop("GROUNDLY_RAG_ENGINE", None)

        core_running = False
        try:
            _step(f"engine={engine}: start Core")
            _run_cmd([groundly, "start"], base_env)
            core_running = True
            _ok()

            _step(f"engine={engine}: groundly models install")
            _run_cmd([groundly, "models", "install"], base_env)
            _ok()

            _step(f"engine={engine}: stop Core before sandbox")
            _run_cmd([groundly, "stop"], base_env)
            core_running = False
            _ok()

            with _witness_proxy() as witness:
                proxy_url = f"http://127.0.0.1:{witness.server_port}"
                sandbox_env = {
                    **base_env,
                    "HTTP_PROXY": proxy_url,
                    "HTTPS_PROXY": proxy_url,
                    "http_proxy": proxy_url,
                    "https_proxy": proxy_url,
                }
                for key in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy"):
                    sandbox_env.pop(key, None)

                sandbox_cmd = ["sandbox-exec", "-f", str(profile_path)]

                core_running = True
                _verify_offline_cycle(
                    groundly=groundly,
                    sandbox_cmd=sandbox_cmd,
                    sandbox_env=sandbox_env,
                    corpus_dir=corpus_dir,
                    subject="offline1",
                    label=f"engine={engine} pass 1",
                )

                _step(f"engine={engine} pass 1: stop Core for restart")
                _run_cmd([groundly, "stop"], sandbox_env)
                core_running = False
                _ok()

                core_running = True
                _verify_offline_cycle(
                    groundly=groundly,
                    sandbox_cmd=sandbox_cmd,
                    sandbox_env=sandbox_env,
                    corpus_dir=corpus_dir,
                    subject="offline2",
                    label=f"engine={engine} pass 2",
                )

                _step(f"engine={engine}: witness proxy recorded zero external attempts")
                if witness.recorded:
                    _fail(f"unexpected external connection attempts: {witness.recorded}")
                _ok("0 attempts")

                _step(f"engine={engine}: delete docling folder and index new file")
                docling_dir = home / "models" / "docling"
                if not docling_dir.is_dir():
                    _fail(f"expected docling folder at {docling_dir}")
                shutil.rmtree(docling_dir)
                extra_dir = tmp / "extra"
                extra_dir.mkdir()
                (extra_dir / "note.md").write_text("# Missing Model\n\nOffline check.\n")

                client = Client()
                failed_job = _wait_job(client, client.index("offline-fail", extra_dir).id)
                if failed_job.state != "failed":
                    _fail(f"expected failed job when docling missing, got {failed_job.state}")
                err_msg = failed_job.error or failed_job.reason or ""
                if "docling" not in err_msg.lower():
                    _fail(f"expected job error to name 'docling', got: {err_msg!r}")
                if "huggingface.co:443" not in witness.recorded:
                    _fail(
                        f"expected witness to record 'huggingface.co:443', got: {witness.recorded}"
                    )
                _ok(f"error={err_msg!r}, witness={witness.recorded}")

                _step(f"engine={engine}: stop sandboxed Core")
                _run_cmd([groundly, "stop"], sandbox_env)
                core_running = False
                _ok()
        finally:
            if core_running:
                subprocess.run([groundly, "stop"], env=base_env, check=False)
            if prev_home is None:
                os.environ.pop("GROUNDLY_HOME", None)
            else:
                os.environ["GROUNDLY_HOME"] = prev_home


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m bench.acceptance.offline")
    parser.add_argument("--engine", choices=("mlx", "torch"), default="mlx")
    args = parser.parse_args(argv)
    run_offline(engine=args.engine)


if __name__ == "__main__":
    main()
