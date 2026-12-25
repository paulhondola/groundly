# Colab Benchmark Script Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two commands run the retrieval benchmark, or index a course, on a rented Colab T4 and always give the machine back.

**Architecture:** `bench/colab.py` runs on the Mac and drives the `colab` command. `bench/colab_job.sh` runs on the machine. It puts each finished result into one folder under its final name, and the Mac fetches a file as soon as it appears there.

**Tech Stack:** Python 3.11+ standard library, bash, the `colab` CLI 0.8.1, `gh`, pytest. No new dependency.

**Spec:** [2026-12-25-colab-bench-design.md](../specs/2026-12-25-colab-bench-design.md)

## Global Constraints

- Work on the branch `colab-bench` in `.claude/worktrees/colab-bench`, one PR. Don't touch the main checkout.
- T4 only, with no option for another GPU. No option skips the question.
- Nothing reaches Colab in Tasks 1 to 3: the tests use a fake `colab`. In Task 4 only synthetic files do, until Paul says yes to APD in chat.
- Nothing on the machine uses `uv run` after the ONNX Runtime swap, because it would put the CPU package back.
- Results, logs and bundles go to `bench/results/` only.
- An edit hook strips unused imports: change the body first, add the import last. Comments state intent, never history.

## Review Focus

- The machine's name is lost on the Mac while the machine still runs: it is stopped by its endpoint (Task 2).
- Ctrl-C while the machine is being created: creation finishes first, then the machine is stopped (Task 2).
- The terminal is closed: treated like Ctrl-C (Task 2).
- One broken PDF in a course: the bundle still comes back, the file is named, and the script exits 1 (Task 3).
- The record of OCR providers is missing altogether: refused, not reported as "no page needed OCR" (Task 3).

---

### Task 1: What may be sent, and the question

**Files:**
- Create: `bench/colab.py`
- Create: `tests/bench/test_colab.py`

**Interfaces, in `bench/colab.py`:**
- `ROOT`, `RESULTS_DIR` and `validate_corpus` are imported from `bench.retrieval.run`.
- `commit_to_run(root: Path) -> str`: the full SHA of `HEAD`.
- `pack(folder: Path, archive: Path) -> Packed`, where `Packed` is a frozen dataclass of `files: int`, `size: int`, `links: int`.
- `ask(folder: Path, packed: Packed) -> None`: returns only on a yes.
- `main(argv: list[str] | None = None) -> None`.

Every refusal is a `SystemExit` with a message that names the cause.

- [ ] **Step 1: Write the failing tests**

A `repo` fixture makes a git repository in `tmp_path` with one commit, pushed to a local bare repository named `origin`. Tests that call `main` point `ROOT` there and `RESULTS_DIR` to a temporary folder. Those that need `bench` past its digest check set `EXPECTED_APD_DIGEST` in `bench.retrieval.run`.

| Test | Asserts |
|---|---|
| `test_the_commit_is_head` | returns `git rev-parse HEAD`; an untracked file doesn't matter |
| `test_uncommitted_changes_are_refused` | a changed tracked file: message contains `uncommitted changes` |
| `test_a_commit_github_does_not_have_is_refused` | a commit that isn't pushed: message contains `isn't on GitHub` |
| `test_the_archive_holds_every_file_under_the_folders_own_name` | for `os/a.pdf` and `os/.x/b.md`: members are exactly `os/a.pdf` and `os/.x/b.md`, `files == 2`, `size` is the sum of their bytes, and every member has `uid == 0` and `uname == ""` |
| `test_links_are_counted_and_not_sent` | a symlink to a file outside: not a member, `links == 1` |
| `test_only_a_yes_sends` | parametrized: `y` and `yes` return; an empty line, `n` and end of input raise `SystemExit` |
| `test_the_question_names_the_folder` | output contains the folder's path, `2 files`, the size, and `Google` |
| `test_a_changed_apd_folder_is_refused` | `main(["bench"])` with `CORPUS` set to a folder with one other file: message contains `digest mismatch` |
| `test_a_bad_course_name_is_refused` | `main(["index", str(folder), "--name", "../x"])`: message contains `--name` |

- [ ] **Step 2: Run them**

Run: `uv run --locked pytest tests/bench/test_colab.py -q`
Expected: an import error for `bench.colab`

- [ ] **Step 3: Implement**

- `commit_to_run`: `git status --porcelain --untracked-files=no`, then `git fetch -q origin`, then `git branch -r --contains HEAD`, which must list something.
- `pack` uses `tarfile`, not macOS `tar`, which adds `._` files and would change the APD digest. Regular files only.
- `ask` says that every file in the folder is sent, gives the number of links left out if there are any, and says that the machine is deleted at the end.
- `CORPUS` is a module constant, `bench/reference/apd-materials`.
- `main` has the subcommands `bench [--runs N]` (default 3, at least 1) and `index FOLDER --name NAME`. `NAME` must match `SubjectName` in `groundly_contracts.rag`. What follows `--` is split off first, kept as a list, and refused for `index`.
- Order: check the commit, check the folder or name, pack into a temporary folder, ask.

- [ ] **Step 4: Run them again**

Run: `uv run --locked pytest tests/bench/test_colab.py -q`
Expected: all pass

- [ ] **Step 5: Commit** with `feat: ask before sending a course to Colab`

### Task 2: A machine that is always given back

**Files:**
- Modify: `bench/colab.py`
- Modify: `tests/bench/test_colab.py`

**Interfaces, in `bench/colab.py`:**
- `rented(name: str) -> Iterator[Machine]`, a context manager.
- `Machine.run(code: str) -> str`: runs Python on the machine, raises `ColabError` if the command fails.
- `Machine.send(local: Path, remote: str) -> None` and `Machine.fetch(remote: str, local: Path) -> None`.
- `ColabError(Exception)`. `colab` is found on `PATH`.

- [ ] **Step 1: Write the fake and the failing tests**

The `fake_colab` fixture puts an executable Python script named `colab` first on `PATH`. It appends each call's arguments and stdin to a file, copies uploaded files into a folder, serves downloads from another, and keeps its machines in a JSON file. It prints what the real one prints: `[NAME] ENDPOINT | Hardware: T4 | …` for a known machine, `[?] ENDPOINT | …` for one whose name was lost, and `[colab] Session 'X' not found.` with exit code 1. A test can make a subcommand fail, take a given time, or lose the name.

| Test | Asserts |
|---|---|
| `test_without_a_yes_nothing_is_rented_or_sent` | `main(["index", str(folder), "--name", "os"])` with a no: the fake has no calls at all |
| `test_the_stop_command_is_printed_once_the_machine_exists` | output contains `colab stop -s NAME` before the body runs |
| `test_the_machine_is_stopped` | parametrized: the body ends normally, raises `ColabError`, raises `KeyboardInterrupt`. No machine is left in the fake |
| `test_a_failed_download_still_stops_it` | `fetch` raises `ColabError`; no machine is left |
| `test_a_lost_name_is_stopped_by_endpoint` | the fake loses the name during the body; no machine is left, and the last stop call has the endpoint |
| `test_ctrl_c_during_creation_waits_and_then_stops` | a child process runs `rented` against a `new` that takes 2 s and gets `SIGINT` after 0.5 s; no machine is left, and the body never ran |
| `test_a_closed_terminal_stops_it` | the same with `SIGHUP` during the body |
| `test_a_machine_that_will_not_stop_is_reported` | `stop` always fails: `SystemExit` whose message has the endpoint, `may still be running` and the stop command |
| `test_no_free_gpu_is_reported` | `new` fails with a 503: the message has its output, and nothing says a machine is running |

- [ ] **Step 2: Run them**

Run: `uv run --locked pytest tests/bench/test_colab.py -q`
Expected: the new tests fail because `rented` doesn't exist

- [ ] **Step 3: Implement**

- Every `colab` call gets `start_new_session=True`, so a Ctrl-C in the terminal reaches only this script. `exec` reads its code from stdin; the others get no stdin.
- While `new` and `stop` run, SIGINT, SIGTERM and SIGHUP are held back and raised as `KeyboardInterrupt` afterwards. Elsewhere all three raise it at once. Set the handlers explicitly, because a program started in the background can inherit an ignored SIGINT.
- After `new`, read the endpoint from the machine's line in `colab sessions`.
- To stop: `stop -s NAME`, and if that fails `stop -s ENDPOINT`. It counts as stopped when a stop succeeded or said `not found`, and `colab sessions` succeeds without listing the endpoint. Try three times, 5 s apart. An empty list alone proves nothing, because `colab` also prints one when its sign-in has expired.
- If `new` fails and `colab sessions` then lists an endpoint that wasn't there before, print it with its stop command. Don't stop it: it may be someone else's.

- [ ] **Step 4: Run them again**

Run: `uv run --locked pytest tests/bench/test_colab.py -q`
Expected: all pass

- [ ] **Step 5: Commit** with `feat: rent a Colab machine and always stop it`

### Task 3: The run and its results

**Files:**
- Create: `bench/colab_job.sh`
- Modify: `bench/colab.py`
- Modify: `tests/bench/test_colab.py`

**Interfaces:**
- `JOB: Path`, a module constant, the path of `bench/colab_job.sh`. `CONTENT = "/content"`.
- `onnxruntime_version(root: Path) -> str`, read from `uv.lock` with `tomllib`.
- `start_code(args: list[str]) -> str` and `poll_code(offset: int) -> str`: Python for `Machine.run`. The poll prints one line, `@@` and then JSON: `{"log": str, "offset": int, "files": [str], "exit": int | None}`.
- `ocr_providers(record: str) -> str`: the sentence for the result, or `SystemExit`.
- The job's arguments: `COMMIT ORT_VERSION bench RUNS [ARGS…]` or `COMMIT ORT_VERSION index NAME FOLDER_NAME`.
- In `out/`: `run-N.tgz` with `gpu.txt`, `cpu.txt`, `memory.txt`, `ocr.txt`, and either `results/*.json` or `bundle.sha256`. For `index` also `bundle.000`, `bundle.001` and so on, all there before `run-1.tgz` appears.

- [ ] **Step 1: Write the failing tests**

The fake answers a poll with the next reply from a list the test gives it.

| Test | Asserts |
|---|---|
| `test_the_lock_names_the_onnxruntime_version` | equals the version `importlib.metadata` gives for `onnxruntime` |
| `test_a_course_is_sent_in_parts` | with `PART_BYTES = 10`: the uploads joined in name order equal the archive, and `course.sha256` holds its digest |
| `test_the_job_is_started_and_followed` | runs `start_code` and `poll_code` with `exec` in one namespace, on a small script in `tmp_path`: the log arrives once, without repeats, and `exit` is the script's code |
| `test_arguments_are_not_read_by_a_shell` | same, with the argument `a b; $(touch x)`: the script receives it unchanged |
| `test_each_run_is_saved_with_its_machine` | two runs: two files in `RESULTS_DIR`, each with its original keys plus `colab` = commit, `gpu`, `driver`, `cpu`, `gpu_peak_mib` (the highest line of `memory.txt`) and `ocr` |
| `test_a_failed_second_run_keeps_the_first` | the job exits 1 after `run-1.tgz`: the first result is saved, the log is saved as `*-colab-failed.log`, the machine is stopped, exit code 1 |
| `test_ocr_on_the_cpu_is_refused` | one session of three opened with `CPUExecutionProvider` first: no result file, message contains `CPU`, the machine is stopped before the job ends |
| `test_ocr_providers` | all on CUDA: `3 of 3 sessions on CUDA`; a worker but no session: `no page needed OCR`; no worker recorded: refused |
| `test_the_bundle_is_checked` | the parts joined give `NAME.groundly`; with one byte changed, no bundle is left and the message contains `SHA-256` |
| `test_a_course_with_a_broken_file_comes_back` | the log has a `failed` file and `job 1 succeeded`: the bundle is saved, the output names the file, exit code 1 |
| `test_an_existing_bundle_is_not_replaced` | `NAME.groundly` exists: refused before the question |
| `test_a_silent_machine_ends_the_run` | every poll fails and `QUIET_S = 0`: exit code 1, the machine is stopped |
| `test_the_time_limit_ends_the_run` | `LIMIT_S = 0`: message contains `3 hours`, the machine is stopped |
| `test_the_job_script_parses` | `bash -n` exits 0 |

- [ ] **Step 2: Run them**

Run: `uv run --locked pytest tests/bench/test_colab.py -q`
Expected: the new tests fail because the names don't exist

- [ ] **Step 3: Write `bench/colab_job.sh`**

Only a real machine can test this file, so its text is fixed here.

```bash
#!/bin/bash
# Runs on the Colab machine. bench/colab.py starts it with
#   COMMIT ORT_VERSION bench RUNS [ARGS...]   or   COMMIT ORT_VERSION index NAME FOLDER_NAME
# A file gets its final name in out/ only when it is complete, because the Mac fetches what it sees.
# No `||` after a function call: bash would then ignore failures inside the function.
set -euo pipefail
commit=$1 ort=$2 mode=$3 what=$4
shift 4
cd /content
mkdir -p out spy parts
lap() { echo "## $1: $SECONDS s"; SECONDS=0; }

cat course.tgz.* >course.tgz
sha256sum --quiet -c course.sha256
pip install -q uv
git clone -q https://github.com/paulhondola/groundly g
cd g
git checkout -q "$commit"
uv sync --locked --no-dev -q
# `uv run` would put the CPU package back, so nothing below uses it.
uv pip uninstall -q --python .venv/bin/python onnxruntime
uv pip install -q --python .venv/bin/python "onnxruntime-gpu==$ort"
.venv/bin/python - <<'PY'
import sys

import onnxruntime
import torch

if not torch.cuda.is_available():
    sys.exit("PyTorch sees no GPU")
if "CUDAExecutionProvider" not in onnxruntime.get_available_providers():
    sys.exit("ONNX Runtime has no CUDA provider, so OCR would run on the CPU")
PY
export PATH=$PWD/.venv/bin:$PATH
lap install

# Writes down the providers of every model the extraction worker opens. The first line shows that
# the worker was watched, so an empty record can't pass for "no OCR".
cat >/content/spy/sitecustomize.py <<'PY'
import json
import os
import sys

if "groundly_rag.extraction.extract_worker" in sys.orig_argv and os.environ.get("OCR_RECORD"):
    import onnxruntime

    def record(value):
        with open(os.environ["OCR_RECORD"], "a") as file:
            file.write(json.dumps(value) + "\n")

    opened = onnxruntime.InferenceSession.__init__

    def init(self, *args, **kwargs):
        opened(self, *args, **kwargs)
        record(self.get_providers())

    onnxruntime.InferenceSession.__init__ = init
    record("worker")
PY

measured() { # FOLDER COMMAND...
    local to=$1
    shift
    mkdir -p "$to"
    nvidia-smi --query-gpu=name,driver_version --format=csv,noheader >"$to/gpu.txt"
    lscpu | sed -n 's/^Model name: *//p' >"$to/cpu.txt"
    nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -lms 500 >"$to/memory.txt" &
    local watch=$!
    (
        export PYTHONPATH=/content/spy OCR_RECORD=$to/ocr.txt
        "$@"
    )
    kill "$watch"
}

hand_over() { # FOLDER
    tar -czf /content/parts/run.tgz -C "$1" .
    mv /content/parts/run.tgz "/content/out/$(basename "$1").tgz"
}

index_course() { # NAME FOLDER
    export GROUNDLY_HOME=/content/home
    mkdir -p "$GROUNDLY_HOME"
    groundly start
    groundly models install
    SECONDS=0
    # index exits 1 for one failed file too. The course is still worth having, so only a job
    # that didn't succeed ends the run.
    groundly index "$1" "$2" --copy | tee /content/index.log || true
    grep -q '^job [0-9]* succeeded' /content/index.log
    lap index
    groundly export "$1" --to /content/bundle -y
    groundly stop
}

if [ "$mode" = bench ]; then
    mkdir -p bench/reference
    tar -xzf /content/course.tgz -C bench/reference
    for n in $(seq "$what"); do
        run=/content/run-$n
        measured "$run" python -m bench.retrieval.run \
            --label "colab-t4-${commit:0:8}-r$n" "$@"
        mkdir "$run/results"
        mv bench/results/*.json "$run/results/"
        hand_over "$run"
        lap "run $n"
    done
else
    mkdir /content/in
    tar -xzf /content/course.tgz -C /content/in
    # The folder keeps its own name: the source is named after it, and citations carry that name.
    measured /content/run-1 index_course "$what" "/content/in/$1"
    (cd /content && sha256sum bundle) >/content/run-1/bundle.sha256
    split -b 32M -d -a 3 /content/bundle /content/parts/bundle.
    mv /content/parts/bundle.* /content/out/
    hand_over /content/run-1
fi
```

- [ ] **Step 4: Implement the rest of `bench/colab.py`**

- Constants: `PART_BYTES` 32 MiB, `POLL_S` 5, `QUIET_S` 600, `LIMIT_S` 3 hours for each command. Measure both limits with `time.time()`, which goes on while the Mac sleeps.
- `colab` puts a whole file in one request, so the course goes up as `course.tgz.000`, `course.tgz.001` and so on.
- `start_code` keeps the `Popen` in a variable of the machine's Python, and `poll_code` asks it for its exit code. A killed job is then noticed at the next poll. A poll sends at most 64 KiB of log and lists `out/`.
- A failed poll is tried again until `QUIET_S` has passed since the last good one.
- Print the log as it arrives. Fetch each new `run-N.tgz` at once, check it and save it before the next poll, so a run on the CPU ends the job early.
- Read `run-N.tgz` with `extractfile` and never unpack it to disk. Use only the base name of a result file.
- After an exit code of 0, all runs must have arrived. Then print the table, or the bundle's path and its import command.

- [ ] **Step 5: Run the tests and the checks**

Run: `uv run --locked pytest tests/bench -q && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked --all-packages lint-imports --no-cache`
Expected: all pass

- [ ] **Step 6: Commit** with `feat: run the benchmark or index a course on Colab`

### Task 4: On a real T4

The machine clones from GitHub, so the branch must be there first.

- [ ] **Step 1:** Run the whole test suite with `uv run --locked pytest -q`. Expected: no failure.
- [ ] **Step 2: Ask Paul to push `colab-bench` and open the PR.** Wait for a yes.
- [ ] **Step 3: Index the synthetic course** (acceptance 4)

  Run: `uv run --locked python -m bench.colab index tests/fixtures/corpus --name colab-check`
  Expected: a bundle in `bench/results/`, OCR on CUDA, no failed file. Import it into a temporary `GROUNDLY_HOME` on a free `GROUNDLY_PORT`, and search it: a hit has a citation with the source name `corpus`.
- [ ] **Step 4: Leave the CPU package in place** (acceptance 5)

  From a script in the scratch folder, set `bench.colab.JOB` to a copy of the job without the two `uv pip` lines and call `main` as in Step 3, with another name. Expected: exit code 1, the log ends with `ONNX Runtime has no CUDA provider`, and nothing was indexed.
- [ ] **Step 5:** Run `colab sessions`. Expected: no `groundly-bench-` machine (acceptance 6).
- [ ] **Step 6: Ask Paul whether APD may go to Google.** This is a question of its own. With a no, skip Step 7 and say in the PR that `bench` was tested only with the fake.
- [ ] **Step 7: Run the benchmark** (acceptance 7)

  Run: `uv run --locked python -m bench.colab bench --runs 3`
  Expected: three result files. Compare `per_query_ranks` with the Mac's result if `hit_exact@8` is below 0.94 or `hit_within1@8` is below 0.98, and explain the questions that changed in the PR. If `bench.retrieval.run` itself fails on Linux, fix that with a test first.
- [ ] **Step 8:** Run `/review` once on the PR. Paul merges, or says that I may.
