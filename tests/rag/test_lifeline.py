"""Tests for groundly_rag.lifeline.exit_at_eof."""

import subprocess
import sys
import textwrap

import psutil


def _run_lifeline(grace: float, *, ignore_term: bool) -> None:
    code = textwrap.dedent(
        f"""
        import signal, subprocess, sys, time
        from groundly_rag.lifeline import exit_at_eof

        if {ignore_term!r}:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        print(child.pid, flush=True)
        exit_at_eof(sys.stdin.buffer, grace={grace!r})
        time.sleep(60)
        """
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        child_pid = int(proc.stdout.readline())
        child = psutil.Process(child_pid)
        proc.stdin.close()
        proc.wait(timeout=10)
        _gone, alive = psutil.wait_procs([child], timeout=5)
        assert alive == []
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_exit_at_eof_grace_zero_kills_process_and_descendants():
    _run_lifeline(0, ignore_term=True)


def test_exit_at_eof_after_grace_kills_process_and_descendants():
    _run_lifeline(0.3, ignore_term=True)


def test_extractor_observes_parent_eof_while_processing_a_request():
    code = textwrap.dedent(
        """
        import time
        from groundly_rag.extraction.extract_worker import serve_stdio

        def busy(path, output, lang, on_page):
            on_page(1)
            time.sleep(60)

        serve_stdio(busy)
        """
    )
    with subprocess.Popen(
        [sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            assert proc.stdin and proc.stdout
            proc.stdin.write('{"in":"example.txt","out":"result","ocr_lang":null}\n')
            proc.stdin.flush()
            assert '"page": 1' in proc.stdout.readline()
            proc.stdin.close()
            proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()
