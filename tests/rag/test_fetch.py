"""Tests for the pinned model catalog and the model fetch process."""

import errno
import hashlib
import http.server
import re
import shutil
import socket
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from groundly_rag.models.catalog import ModelFile, ModelSpec, catalog
from groundly_rag.models.fetch import FetchFailed, fetch, staging_dir


@dataclass
class _StubServer:
    url: str
    files: dict[str, bytes] = field(default_factory=dict)
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    cut_after: dict[str, int] = field(default_factory=dict)
    ignore_range: bool = False
    status_override: dict[str, int] = field(default_factory=dict)
    redirects: dict[str, str] = field(default_factory=dict)
    _httpd: Any = None
    _thread: threading.Thread | None = None

    def clear_requests(self) -> None:
        self.requests.clear()


@pytest.fixture
def server():
    srv = _StubServer(url="")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            headers = {k.lower(): v for k, v in self.headers.items()}
            srv.requests.append((self.path, headers))

            if self.path in srv.redirects:
                self.send_response(302)
                self.send_header("Location", srv.redirects[self.path])
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if self.path in srv.status_override:
                code = srv.status_override[self.path]
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            data = srv.files.get(self.path)
            if data is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            start = 0
            range_hdr = headers.get("range")
            if range_hdr and not srv.ignore_range:
                m = re.fullmatch(r"bytes=(\d+)-", range_hdr)
                if m:
                    start = int(m.group(1))
                    if start >= len(data):
                        self.send_response(416)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    payload = data[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    cut = srv.cut_after.pop(self.path, None)
                    to_send = payload[:cut] if cut is not None else payload
                    self.wfile.write(to_send)
                    self.wfile.flush()
                    self.close_connection = True
                    return

            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            cut = srv.cut_after.pop(self.path, None)
            to_send = data[:cut] if cut is not None else data
            self.wfile.write(to_send)
            self.wfile.flush()
            self.close_connection = True

        def log_message(self, format: str, *args: Any) -> None:
            return

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    srv.url = f"http://127.0.0.1:{port}"
    srv._httpd = httpd
    srv._thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv._thread.start()
    try:
        yield srv
    finally:
        httpd.shutdown()
        httpd.server_close()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_tiny_spec(
    data: bytes,
    *,
    name: str = "tiny",
    repo: str = "org/tiny",
    revision: str = "a" * 40,
    filename: str = "weights.bin",
    form: str = "",
    scratch: int = 0,
    finish=None,
) -> ModelSpec:
    if finish is None:

        def _finish(src: Path, out: Path) -> None:
            (out / "converted.bin").write_bytes((src / filename).read_bytes() + b":converted")

        finish = _finish

    return ModelSpec(
        name=name,
        files=(
            ModelFile(
                repo=repo,
                revision=revision,
                path=filename,
                size=len(data),
                sha256=_sha256(data),
                dest=filename,
            ),
        ),
        finish=finish,
        form=form,
        scratch=scratch,
    )


def _route(f: ModelFile) -> str:
    return f"/{f.repo}/resolve/{f.revision}/{f.path}"


def test_a_fetched_model_is_a_folder_holding_only_what_finish_wrote(server, tmp_path):
    payload = b"hello-tiny-weights"
    spec = _make_tiny_spec(payload, form="mlx")
    server.files[_route(spec.files[0])] = payload

    older = tmp_path / "tiny" / f"{'0' * 12}-mlx"
    older.mkdir(parents=True)
    (older / "stale.bin").write_bytes(b"old")
    abandoned_staging = tmp_path / "tiny" / f".{'0' * 12}-mlx.staging"
    abandoned_staging.mkdir(parents=True)
    (abandoned_staging / "partial").write_bytes(b"leftover")

    final = fetch(spec, tmp_path, endpoint=server.url)

    assert final == tmp_path / "tiny" / spec.folder
    assert [p.name for p in final.iterdir()] == ["converted.bin"]
    assert (final / "converted.bin").read_bytes() == payload + b":converted"
    assert [p.name for p in (tmp_path / "tiny").iterdir()] == [spec.folder]
    assert not staging_dir(tmp_path, spec).exists()


def test_a_wrong_checksum_installs_nothing_and_the_next_fetch_succeeds(server, tmp_path):
    good = b"good-model-bytes"
    bad = b"bad!-model-bytes"
    spec = _make_tiny_spec(good)
    route = _route(spec.files[0])
    server.files[route] = bad

    with pytest.raises(FetchFailed, match="failed its check"):
        fetch(spec, tmp_path, endpoint=server.url)

    final = tmp_path / "tiny" / spec.folder
    assert not final.exists()
    staged = staging_dir(tmp_path, spec) / "source" / spec.files[0].dest
    assert not staged.exists()

    server.files[route] = good
    installed = fetch(spec, tmp_path, endpoint=server.url)
    assert installed == final
    assert (installed / "converted.bin").read_bytes() == good + b":converted"


def test_a_cut_download_resumes_and_is_verified_whole(server, tmp_path):
    payload = b"0123456789abcdefghijklmnopqrstuvwxyz" * 10
    spec = _make_tiny_spec(payload)
    route = _route(spec.files[0])
    server.files[route] = payload
    cut_at = len(payload) // 2
    server.cut_after[route] = cut_at

    with pytest.raises(FetchFailed, match="no network"):
        fetch(spec, tmp_path, endpoint=server.url)

    staged = staging_dir(tmp_path, spec) / "source" / spec.files[0].dest
    assert staged.is_file()
    assert staged.stat().st_size == cut_at

    server.clear_requests()
    final = fetch(spec, tmp_path, endpoint=server.url)

    assert len(server.requests) == 1
    assert server.requests[0][1].get("range") == f"bytes={cut_at}-"
    assert (final / "converted.bin").read_bytes() == payload + b":converted"


def test_a_server_that_ignores_range_starts_the_file_over(server, tmp_path):
    payload = b"range-ignored-payload-" * 8
    spec = _make_tiny_spec(payload)
    route = _route(spec.files[0])
    server.files[route] = payload
    cut_at = 37
    server.cut_after[route] = cut_at

    with pytest.raises(FetchFailed, match="no network"):
        fetch(spec, tmp_path, endpoint=server.url)

    server.ignore_range = True
    server.clear_requests()
    final = fetch(spec, tmp_path, endpoint=server.url)

    assert server.requests[0][1].get("range") == f"bytes={cut_at}-"
    assert (final / "converted.bin").read_bytes() == payload + b":converted"


def test_a_failed_finish_installs_nothing(server, tmp_path):
    payload = b"ok-bytes"

    def broken_finish(_src: Path, out: Path) -> None:
        (out / "partial.safetensors").write_bytes(b"half")
        raise RuntimeError("boom")

    spec = _make_tiny_spec(payload, finish=broken_finish)
    server.files[_route(spec.files[0])] = payload

    with pytest.raises(FetchFailed, match="conversion failed"):
        fetch(spec, tmp_path, endpoint=server.url)

    assert not (tmp_path / "tiny" / spec.folder).exists()
    assert not (staging_dir(tmp_path, spec) / "out").exists()


def test_too_little_disk_is_named_before_any_request(server, tmp_path, monkeypatch):
    payload = b"x" * 1000
    spec = _make_tiny_spec(payload, scratch=500)
    server.files[_route(spec.files[0])] = payload

    usage = type(shutil.disk_usage(tmp_path))(total=10_000, used=9_000, free=1_000)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage)

    with pytest.raises(FetchFailed, match="not enough disk space"):
        fetch(spec, tmp_path, endpoint=server.url)

    assert server.requests == []


def test_no_network_is_named(tmp_path):
    spec = _make_tiny_spec(b"abc")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]

    with pytest.raises(FetchFailed, match="no network"):
        fetch(spec, tmp_path, endpoint=f"http://127.0.0.1:{closed_port}")


def test_no_request_carries_credentials(server, tmp_path, monkeypatch):
    payload = b"public-bytes"
    spec = _make_tiny_spec(payload)
    server.files[_route(spec.files[0])] = payload

    netrc_file = tmp_path / "netrc"
    netrc_file.write_text("machine 127.0.0.1 login user password secret\n")
    monkeypatch.setenv("HF_TOKEN", "hf_secret_token")
    monkeypatch.setenv("HUGGING_FACE_HUB_TOKEN", "hf_secret_token_2")
    monkeypatch.setenv("NETRC", str(netrc_file))

    fetch(spec, tmp_path, endpoint=server.url)

    assert len(server.requests) == 1
    assert all("authorization" not in hdrs for _, hdrs in server.requests)


def test_the_catalog_pins_full_commits_and_hashes():
    for mlx in (True, False):
        for spec in catalog(mlx=mlx).values():
            assert all(re.fullmatch(r"[0-9a-f]{40}", f.revision) for f in spec.files)
            assert all(re.fullmatch(r"[0-9a-f]{64}", f.sha256) and f.size > 0 for f in spec.files)
    assert list(catalog(mlx=True)) == [
        "bge-m3",
        "bge-reranker-v2-m3",
        "docling",
        "granite",
        "mineru",
    ]


@pytest.mark.parametrize(
    ("mlx", "files", "repo"),
    [(True, 13, "granite-docling-258M-mlx"), (False, 12, "granite-docling-258M")],
)
def test_granite_is_optional_and_lands_where_docling_looks(tmp_path, mlx, files, repo):
    spec = catalog(mlx=mlx)["granite"]
    assert (spec.engine_title, spec.form, spec.scratch) == ("Granite", "mlx" if mlx else "torch", 0)
    assert len(spec.files) == files
    source, out = tmp_path / "source", tmp_path / "out"
    for file in spec.files:
        assert file.repo == f"ibm-granite/{repo}"
        (source / file.dest).parent.mkdir(parents=True, exist_ok=True)
        (source / file.dest).write_bytes(file.path.encode())
    spec.finish(source, out)
    installed = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert installed == sorted(f"ibm-granite--{repo}/{file.path}" for file in spec.files)


@pytest.mark.parametrize("mlx", [True, False])
def test_mineru_is_optional_and_the_same_on_both_runtimes(tmp_path, mlx):
    spec = catalog(mlx=mlx)["mineru"]
    assert (spec.engine_title, spec.form, spec.scratch) == ("MinerU", "", 0)
    assert spec.files == catalog(mlx=not mlx)["mineru"].files
    assert len(spec.files) == 11
    source, out = tmp_path / "source", tmp_path / "out"
    source.mkdir()
    for file in spec.files:
        assert file.repo == "opendatalab/MinerU2.5-Pro-2605-1.2B"
        (source / file.dest).write_bytes(file.path.encode())
    spec.finish(source, out)
    installed = sorted(p.relative_to(out).as_posix() for p in out.rglob("*"))
    assert installed == sorted(file.path for file in spec.files)


def test_http_404_is_named(server, tmp_path):
    spec = _make_tiny_spec(b"abc", filename="pytorch_model.bin")
    with pytest.raises(FetchFailed, match=r"answered HTTP 404 for pytorch_model\.bin"):
        fetch(spec, tmp_path, endpoint=server.url)


def test_existing_final_folder_skips_requests(server, tmp_path):
    payload = b"abc"
    spec = _make_tiny_spec(payload)
    final = tmp_path / "tiny" / spec.folder
    final.mkdir(parents=True)

    got = fetch(spec, tmp_path, endpoint=server.url)
    assert got == final
    assert server.requests == []


def test_redirects_are_followed(server, tmp_path):
    payload = b"redirected-bytes"
    spec = _make_tiny_spec(payload)
    route = _route(spec.files[0])
    server.redirects[route] = "/cdn/blob"
    server.files["/cdn/blob"] = payload

    final = fetch(spec, tmp_path, endpoint=server.url)
    assert (final / "converted.bin").read_bytes() == payload + b":converted"


def test_corrupt_staged_file_is_deleted_before_downloading(server, tmp_path):
    payload = b"exact-bytes"
    spec = _make_tiny_spec(payload)
    server.files[_route(spec.files[0])] = payload

    staged = staging_dir(tmp_path, spec) / "source" / spec.files[0].dest
    staged.parent.mkdir(parents=True, exist_ok=True)
    # Full size, wrong bytes
    staged.write_bytes(b"X" * len(payload))

    final = fetch(spec, tmp_path, endpoint=server.url)
    assert (final / "converted.bin").read_bytes() == payload + b":converted"

    # Larger than expected size in a fresh staging folder
    shutil.rmtree(final)
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_bytes(payload + b"extra")
    final = fetch(spec, tmp_path, endpoint=server.url)
    assert (final / "converted.bin").read_bytes() == payload + b":converted"


def test_catalog_forms_scratch_revisions_and_docling_layout(tmp_path):
    mlx_cat = catalog(mlx=True)
    torch_cat = catalog(mlx=False)

    assert [f.path for f in mlx_cat["bge-m3"].files] == [
        "pytorch_model.bin",
        "sparse_linear.pt",
        "tokenizer.json",
    ]
    assert len(torch_cat["bge-m3"].files) == 7
    assert mlx_cat["bge-m3"].form == "mlx"
    assert torch_cat["bge-m3"].form == "torch"
    assert mlx_cat["bge-m3"].scratch == 2271145830 // 2
    assert torch_cat["bge-m3"].scratch == 0

    assert [f.path for f in mlx_cat["bge-reranker-v2-m3"].files] == [
        "model.safetensors",
        "tokenizer.json",
    ]
    assert len(torch_cat["bge-reranker-v2-m3"].files) == 5
    assert mlx_cat["bge-reranker-v2-m3"].scratch == 2271071852 // 2
    assert torch_cat["bge-reranker-v2-m3"].scratch == 0

    doc = mlx_cat["docling"]
    assert doc.form == ""
    assert doc.scratch == 0
    assert doc.revision == "8f39ad3c0b4c-fc0f2d45e221-5617a9f61b02"
    assert doc.folder == doc.revision
    assert doc == torch_cat["docling"]

    # Verify docling finish lays out HF cache snapshots, refs (without trailing newline), and root tokenizer
    src = tmp_path / "src"
    out = tmp_path / "out"
    out.mkdir()
    for f in doc.files:
        p = src / f.dest
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f"data:{f.path}".encode())

    doc.finish(src, out)

    assert (out / "tokenizer.json").read_bytes() == b"data:tokenizer.json"
    assert (out / "models--docling-project--docling-layout-heron/refs/main").read_text() == (
        "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8"
    )
    assert (out / "models--docling-project--docling-models/refs/v2.3.0").read_text() == (
        "fc0f2d45e2218ea24bce5045f58a389aed16dc23"
    )
    assert (
        out
        / "models--docling-project--docling-models/snapshots"
        / "fc0f2d45e2218ea24bce5045f58a389aed16dc23"
        / "model_artifacts/tableformer/accurate/tm_config.json"
    ).read_bytes() == b"data:model_artifacts/tableformer/accurate/tm_config.json"


def test_fetch_cli_main_success_and_failure(server, tmp_path):
    env = {"PATH": "", "HF_ENDPOINT": server.url}

    # Unknown model exits 1 with reason on stderr's last line while stdin stays open
    proc_bad = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "groundly_rag.models.fetch",
            "--engine",
            "torch",
            "nope",
            str(tmp_path),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        assert proc_bad.wait(timeout=15) == 1
        assert proc_bad.stderr is not None
        err_bad = proc_bad.stderr.read().decode()
        assert "RuntimeWarning" not in err_bad
        assert err_bad.strip().splitlines()[-1]
    finally:
        if proc_bad.stdin is not None:
            proc_bad.stdin.close()
        if proc_bad.poll() is None:
            proc_bad.kill()

    # Point HF_ENDPOINT at our stub server and expect HTTP 404 failure reason on stderr's last line
    proc_404 = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "groundly_rag.models.fetch",
            "--engine",
            "torch",
            "bge-m3",
            str(tmp_path),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        assert proc_404.wait(timeout=15) == 1
        assert proc_404.stderr is not None
        last_line = proc_404.stderr.read().decode().strip().splitlines()[-1]
        assert "answered HTTP 404" in last_line
    finally:
        if proc_404.stdin is not None:
            proc_404.stdin.close()
        if proc_404.poll() is None:
            proc_404.kill()

    # Successful CLI fetch over HF_ENDPOINT with a tiny catalog entry exits 0 via __main__
    payload = b"cli-tiny-weights"
    spec = _make_tiny_spec(payload, name="tiny-cli", form="torch")
    server.files[_route(spec.files[0])] = payload
    runner = (
        "import runpy; "
        "import groundly_rag.models.catalog as c; "
        f"spec = c.ModelSpec(name='tiny-cli', files=(c.ModelFile('org/tiny', {'a' * 40!r}, "
        f"'weights.bin', {len(payload)}, {_sha256(payload)!r}, 'weights.bin'),), "
        "finish=lambda s, o: (o / 'ok.bin').write_bytes((s / 'weights.bin').read_bytes()), form='torch'); "
        "c.catalog = lambda *, mlx: {'tiny-cli': spec}; "
        "runpy.run_module('groundly_rag.models.fetch', run_name='__main__')"
    )
    proc_ok = subprocess.Popen(
        [sys.executable, "-c", runner, "--engine", "torch", "tiny-cli", str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        assert proc_ok.wait(timeout=15) == 0
        assert (tmp_path / "tiny-cli" / spec.folder / "ok.bin").read_bytes() == payload
    finally:
        if proc_ok.stdin is not None:
            proc_ok.stdin.close()
        if proc_ok.poll() is None:
            proc_ok.kill()


def test_fetch_process_exits_when_stdin_closes(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class SlowHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            started.set()
            release.wait(timeout=10)

        def log_message(self, format: str, *args: Any) -> None:
            return

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "groundly_rag.models.fetch",
            "--engine",
            "torch",
            "bge-m3",
            str(tmp_path),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": "", "HF_ENDPOINT": f"http://127.0.0.1:{port}"},
    )
    try:
        assert started.wait(timeout=10)
        assert proc.stdin is not None
        proc.stdin.close()
        rc = proc.wait(timeout=5)
        assert rc != 0
    finally:
        release.set()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        httpd.shutdown()
        httpd.server_close()


def test_importing_models_loads_no_framework():
    code = (
        "import sys, groundly_rag.models.catalog, groundly_rag.models.fetch;"
        "bad = [m for m in ('mlx.core', 'torch', 'FlagEmbedding', 'docling')"
        " if m in sys.modules]; print(bad); sys.exit(bool(bad))"
    )
    proc = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_catalog_mlx_and_torch_finish_behaviors(tmp_path, monkeypatch):
    import groundly_rag.embedding.convert as convert_mod

    calls: list[tuple[str, Path, Path]] = []

    def fake_main(src: Path, out: Path) -> None:
        calls.append(("bge-m3", src, out))
        (out / "model.safetensors").write_bytes(b"f16")
        (out / "sparse_linear.safetensors").write_bytes(b"sp")

    def fake_reranker(src: Path, out: Path) -> None:
        calls.append(("reranker", src, out))
        (out / "model.safetensors").write_bytes(b"f16-rer")

    monkeypatch.setattr(convert_mod, "main", fake_main)
    monkeypatch.setattr(convert_mod, "main_reranker", fake_reranker)

    mlx_cat = catalog(mlx=True)

    # bge-m3 MLX finish converts and copies tokenizer.json
    src1, out1 = tmp_path / "s1", tmp_path / "o1"
    src1.mkdir()
    out1.mkdir()
    (src1 / "pytorch_model.bin").write_bytes(b"raw")
    (src1 / "sparse_linear.pt").write_bytes(b"sp")
    (src1 / "tokenizer.json").write_bytes(b"tok-bge")
    mlx_cat["bge-m3"].finish(src1, out1)
    assert calls[0] == ("bge-m3", src1, out1)
    assert sorted(p.name for p in out1.iterdir()) == [
        "model.safetensors",
        "sparse_linear.safetensors",
        "tokenizer.json",
    ]
    assert (out1 / "tokenizer.json").read_bytes() == b"tok-bge"

    # bge-reranker-v2-m3 MLX finish converts and copies tokenizer.json
    src2, out2 = tmp_path / "s2", tmp_path / "o2"
    src2.mkdir()
    out2.mkdir()
    (src2 / "model.safetensors").write_bytes(b"raw-rer")
    (src2 / "tokenizer.json").write_bytes(b"tok-rer")
    mlx_cat["bge-reranker-v2-m3"].finish(src2, out2)
    assert calls[1] == ("reranker", src2, out2)
    assert sorted(p.name for p in out2.iterdir()) == ["model.safetensors", "tokenizer.json"]
    assert (out2 / "tokenizer.json").read_bytes() == b"tok-rer"

    # torch finish moves all declared files into out
    torch_cat = catalog(mlx=False)
    src3, out3 = tmp_path / "s3", tmp_path / "o3"
    src3.mkdir()
    out3.mkdir()
    for f in torch_cat["bge-m3"].files:
        (src3 / f.dest).write_bytes(f.path.encode())
    torch_cat["bge-m3"].finish(src3, out3)
    assert sorted(p.name for p in out3.iterdir()) == sorted(
        f.dest for f in torch_cat["bge-m3"].files
    )


def test_local_oserror_during_download_is_reported_as_filesystem_error(
    server, tmp_path, monkeypatch
):
    payload = b"hello-fs-error"
    spec = _make_tiny_spec(payload)
    server.files[_route(spec.files[0])] = payload

    orig_open = Path.open

    def fail_on_staged(self: Path, *args: Any, **kwargs: Any):
        if self.name == spec.files[0].dest and "wb" in args:
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_on_staged)
    with pytest.raises(FetchFailed) as info:
        fetch(spec, tmp_path, endpoint=server.url)
    msg = str(info.value)
    assert "no network" not in msg
    assert "Permission denied" in msg or "filesystem" in msg


def test_stale_staging_out_is_removed_before_disk_usage_check(server, tmp_path, monkeypatch):
    payload = b"ok-bytes"
    spec = _make_tiny_spec(payload)
    server.files[_route(spec.files[0])] = payload

    stale_out = staging_dir(tmp_path, spec) / "out"
    stale_out.mkdir(parents=True)
    (stale_out / "leftover.bin").write_bytes(b"stale-conversion-output")

    orig_disk_usage = shutil.disk_usage
    saw_out_exists: list[bool] = []

    def check_usage(path: Path):
        saw_out_exists.append(stale_out.exists())
        return orig_disk_usage(path)

    monkeypatch.setattr(shutil, "disk_usage", check_usage)
    final = fetch(spec, tmp_path, endpoint=server.url)
    assert saw_out_exists == [False]
    assert (final / "converted.bin").read_bytes() == payload + b":converted"


def test_fetch_preserves_unrelated_siblings(server, tmp_path):
    spec = _make_tiny_spec(b"model")
    server.files[_route(spec.files[0])] = b"model"
    note = tmp_path / spec.name / "notes" / "keep.txt"
    note.parent.mkdir(parents=True)
    note.write_text("course")
    fetch(spec, tmp_path, endpoint=server.url)
    assert note.read_text() == "course"


@pytest.mark.parametrize("part", ["root", "model", "revision", "staging", "source", "file", "out"])
def test_fetch_refuses_redirected_paths_before_writing(server, tmp_path, part):
    root = tmp_path / "models"
    spec = _make_tiny_spec(b"model")
    server.files[_route(spec.files[0])] = b"model"
    staging = staging_dir(root, spec)
    paths = {
        "root": root,
        "model": root / spec.name,
        "revision": root / spec.name / spec.folder,
        "staging": staging,
        "source": staging / "source",
        "file": staging / "source" / spec.files[0].dest,
        "out": staging / "out",
    }
    external = tmp_path / "course"
    external.mkdir()
    note = external / "keep.txt"
    note.write_text("x")
    link = paths[part]
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(note if part == "file" else external, target_is_directory=part != "file")
    with pytest.raises(FetchFailed, match="link"):
        fetch(spec, root, endpoint=server.url)
    assert not server.requests
    assert list(external.iterdir()) == [note]
    assert note.read_text() == "x"


def test_fetch_rejects_a_revision_redirected_during_conversion(server, tmp_path):
    outside = tmp_path / "course"
    outside.mkdir()

    def redirect(source, out):
        (out / "weights.bin").write_bytes(b"model")
        (out.parent.parent / spec.folder).symlink_to(outside, target_is_directory=True)

    spec = _make_tiny_spec(b"model", finish=redirect)
    server.files[_route(spec.files[0])] = b"model"
    older = tmp_path / spec.name / ("0" * 12)
    older.mkdir(parents=True)
    with pytest.raises(FetchFailed, match="link"):
        fetch(spec, tmp_path, endpoint=server.url)
    assert older.is_dir()
    assert not list(outside.iterdir())


@pytest.mark.parametrize("response", [b"wrong", b"oversized"])
def test_failed_download_never_unlinks_a_redirected_destination(
    server, tmp_path, monkeypatch, response
):
    from contextlib import contextmanager

    spec = _make_tiny_spec(b"model")
    server.files[_route(spec.files[0])] = response
    source = staging_dir(tmp_path, spec) / "source"
    outside = tmp_path / "course"
    outside.mkdir()
    note = outside / spec.files[0].dest
    note.write_text("course")
    original_open = Path.open

    @contextmanager
    def redirect_after_write(path, *args, **kwargs):
        with original_open(path, *args, **kwargs) as fp:
            yield fp
        source.rename(source.with_name("original"))
        source.symlink_to(outside, target_is_directory=True)

    def open_file(path, *args, **kwargs):
        if path == source / spec.files[0].dest:
            return redirect_after_write(path, *args, **kwargs)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_file)
    with pytest.raises(FetchFailed, match="link"):
        fetch(spec, tmp_path, endpoint=server.url)
    assert note.read_text() == "course"
