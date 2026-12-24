# Phase 8c — Agent runs on Linux Implementation Plan

Run with `/deliver`.

**Goal:** The three run buttons work on Linux: the student's own Claude runs inside a bubblewrap sandbox, reaches only its provider and writes only through the gates.

**Architecture:** The Sandbox service gains a second way to confine a launch. On Linux it starts `/usr/bin/bwrap` with an almost empty root, a system-call filter and a network namespace of the run's own. A stub inside hands its loopback listener to the service, which serves an egress proxy on it from outside. A trial launch decides whether this computer can sandbox, and its cause and command travel through Core to the page. The bridge's Claude profile learns Linux's paths and runs `claude auth status` before each launch.

**Tech Stack:** Python ≥3.11 and <3.15 standard library (`socket.send_fds`, `os.memfd_create`, `os.pidfd_open`), the distribution's bubblewrap (0.8.0 to 0.12.0 were tried), FastAPI, uvicorn, psutil, pytest, GitHub Actions, Apple `container` for Linux tests on a Mac. No new dependency.

**Spec:** [Phase 8c design](../specs/2026-12-24-v2-phase-8c-linux-sandbox-design.md) · [Phase 8a design](../specs/2026-12-21-v2-phase-8a-agent-runs-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.github/workflows/ci.yml`

The spec's checks 30 to 33 happen before the merge, by hand. They are not tasks. Task 8 starts with a gate that needs Paul.

## Global Constraints

- Work from the repository root on branch `v2-phase-8c`. Read `AGENTS.md`, its three rule files and the spec first. `.claude/rules/architecture.md` already changed with the spec.
- Run Python only through `uv run --locked`, except inside `tooling/linux.sh`.
- **Linux tests from a Mac:** `tooling/linux.sh <image> <command…>` (Task 1) runs a command on a copy of the working tree in a container. Tasks 3 to 8 run their Linux tests on `ubuntu:26.04` and `debian:12`, both at once. Its kernel has no AppArmor, so Ubuntu's profile cause and criterion 16 can be proven only in CI: say so, never claim them locally. Never touch a container whose name starts with `p-`, except `p-u26` at Task 8's gate.
- Tests that need the real sandbox carry `pytest.mark.slow` and `pytest.mark.skipif(sys.platform != "linux", reason="bubblewrap is Linux only")`. They never skip because the sandbox is missing: on Linux they then fail. The one exception is the crash test, which also needs a crash handler.
- The macOS sandbox tests stay unchanged: `tests/sandbox/test_seatbelt.py`, `tests/bridge/test_claude_sandbox.py`, `tests/e2e/test_confined_run.py`. Tasks 2, 3, 6 and 8 run them on the Mac: `uv run --locked pytest -m slow -q tests/sandbox/test_seatbelt.py tests/bridge/test_claude_sandbox.py tests/e2e/test_confined_run.py`.
- No test starts Claude, uses an account or the network. No setting, environment variable or request field turns the sandbox off or changes a profile or a host. Doubles are arguments of `create_app` that only tests pass, or module attributes that a test patches.
- A security test reads the effect where it is received: a listener's record, a file on the host, a process list. Each has a control that shows the same probe succeeding without the control under test.
- Never read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests use a temporary `GROUNDLY_HOME` and a free port.
- Limits, exactly: work folder 256 MB, `/tmp` and `/dev/shm` 64 MB each; request head 8 KB and 10 s; 32 connections; path checks 10 s; host check 10 s in all; bubblewrap start 10 s; trial 10 s, repeated at most every 5 s; `/health` waits 0.3 s for one; sign-in answer 20 s, its process killed after 90 s; 4 s at service stop.
- Causes stay within 200 characters. Sentences the spec quotes are used word for word.
- No path, host name, agent text or answer of `claude auth status` enters a log or a trace.
- No public DTO, route, page, CLI or MCP change, and no database change. If `uv run --locked python -m tooling.export_openapi` changes a file, something went wrong.
- Nothing from the spec's **Later** list is built. What happens until then is built and tested.
- 8d may land first. It touches the same lines of `docs/v2/architecture-map.md`; no code of 8c needs it.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- Each task ends green on its own tests, on those named in its run step, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check .`, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.

## Review Focus

1. The adapter, Node or Python is reached through links, such as nvm's, fnm's or uv's `python3.14` folder. Every link on the way exists inside the sandbox and the program starts (Task 3).
2. A course folder that contains the npm prefix, or lies in it. The run is refused and names the folder, instead of opening it (Task 2).
3. The student has never signed in, so there is no `.credentials.json`. The run ends with the sign-in sentence, not with a mount error (Tasks 3 and 7).
4. Two runs start at once with an expired login. One check renews it and the other waits, so the login is renewed once (Task 7).
5. The student installs bubblewrap or loads the profile while Groundly runs. The next look at the agents finds it, without a restart (Task 5).

## File structure

| Path | Holds |
| --- | --- |
| `tooling/linux.sh` | Runs a workspace command on Linux from a Mac |
| `tooling/real_run.py` | Runs the flows with the real Claude in a Linux container; for the gate and Paul's checks |
| `packages/contracts/src/groundly_contracts/sandbox.py` | The new fields and Core's quick check |
| `services/sandbox/src/groundly_sandbox/apart.py` | Blocking work in a thread of its own, with a limit |
| `services/sandbox/src/groundly_sandbox/policy.py` | What a launch may ask for; the overlap rule for Linux |
| `services/sandbox/src/groundly_sandbox/seccomp.py` | The system-call filter for two processors |
| `services/sandbox/src/groundly_sandbox/stub.py` | What runs inside before the agent |
| `services/sandbox/src/groundly_sandbox/bubblewrap.py` | The command line, a start and an end |
| `services/sandbox/src/groundly_sandbox/proxy.py` | The egress proxy and the host check |
| `services/sandbox/src/groundly_sandbox/support.py` | The trial, its causes and when it repeats |
| `services/bridge/src/groundly_bridge/signin.py` | `claude auth status` before a launch |
| `tests/sandbox/linux.py`, `tests/sandbox/follow_commands.py` | Helpers, not tests |

---

### Task 1: Contracts, the quick check and a way to test on Linux

**Files:**
- Create: `tooling/linux.sh`
- Modify: `packages/contracts/src/groundly_contracts/sandbox.py`, `pyproject.toml` (two import contracts)
- Test: `tests/contracts/test_run_contracts.py`, `tests/architecture/test_import_contracts.py`, `tests/integration/test_runs.py`

**Interfaces (produces):**
- `LaunchRequest.hosts: list[str] = []`: names the run may reach. `SandboxSupport.install_command: str | None = None`. Both have defaults, because the unchanged macOS tests don't send them.
- `Launched`'s docstring says: `folder` is the working folder, and `socket` is a path of its own that need not lie in it.
- `platform_support() -> SandboxSupport`, re-evaluated on each call. It starts no program.

- [x] **Step 1: Write `tooling/linux.sh`**, executable, exactly as below. It was tried on Ubuntu 26.04 and Debian 12.

```bash
#!/bin/bash
# Run a command of this workspace on Linux from a Mac, in a container of its own per image. It
# gets a copy of the working tree and no mount, so nothing it runs can touch this checkout or
# the home folder.
#   tooling/linux.sh ubuntu:26.04 pytest tests/sandbox -m slow -q
# Needs Apple's `container` (brew install container; container system start). The first use of an
# image takes a few minutes. PyTorch and its CUDA libraries are left out (6 GB): no test meant
# for this loads a real model. Don't wrap it in `timeout`: a test's own server hears the signal.
# CONTAINER and CONTAINER_USER name an existing container and its user instead.
set -eu
unset SSH_AUTH_SOCK
image=$1
shift
name=${CONTAINER:-groundly-$(echo "$image" | tr ':/' '--')}
user=${CONTAINER_USER:-student}
cd "$(git rev-parse --show-toplevel)"
inside() { container exec --interactive --user "$user" --env "HOME=/home/$user" "$name" "$@"; }
if ! container inspect "$name" 2>/dev/null | grep -q '"id"'; then
    # Each container is a virtual machine of its own. Without its masks over /proc, bubblewrap can
    # mount one, as it can on a real computer.
    container run --detach --name "$name" --init --cpus 4 --memory 4g --cap-add ALL \
        --masked-path NONE --read-only-path NONE "$image" sleep infinity
    container exec "$name" sh -ec '
        apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
            bubblewrap ca-certificates curl git >/dev/null
        useradd --create-home --shell /bin/bash "$1"' sh "$user"
    inside sh -c 'curl -LsSf https://astral.sh/uv/install.sh | sh' </dev/null
fi
container start "$name" >/dev/null 2>&1 || true
# Tracked and new files as they are now; what was deleted here is deleted there.
git ls-files -z --cached --others --exclude-standard | while IFS= read -r -d '' f; do
    if [ -e "$f" ]; then printf '%s\0' "$f"; fi
done | COPYFILE_DISABLE=1 tar --null --no-xattrs -T - -cf - | inside sh -ec '
    mkdir -p ~/groundly && cd ~/groundly
    find . -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
    tar -xf -'
inside sh -ec 'cd ~/groundly; PATH=$HOME/.local/bin:$PATH
    skip=$(sed -nE "s/^name = \"(nvidia-.*|torch|torchvision)\"/--no-install-package \1/p" uv.lock)
    uv sync --locked --quiet $skip
    exec uv run --no-sync "$@"' sh "$@" </dev/null
```

Run: `tooling/linux.sh ubuntu:26.04 pytest tests/sandbox -m "not slow" -q` and the same with `debian:12`. Expected: all pass.

- [x] **Step 2: Write the failing contract tests.** In `tests/contracts/test_run_contracts.py`, take the Linux case out of `test_another_platform_has_no_sandbox_and_names_the_cause`, whose sentence stays for every other system, and add tests that patch `sys.platform` to `linux` plus the module's own names for the processor, the kernel release, the bubblewrap path and os-release:

| Test | Found | `supported`, `cause`, `install_command` |
| --- | --- | --- |
| `test_linux_with_bubblewrap_passes_the_quick_check` | `x86_64`, `aarch64` | `True, None, None` |
| `test_another_processor_is_named` | `riscv64` | cause `agent runs need an x86-64 or arm64 processor`, no command |
| `test_wsl_is_refused` | release `5.15.167.4-microsoft-standard-WSL2`, and one spelled `Microsoft` | cause `agent runs aren't supported on WSL yet`, no command, also when bubblewrap is missing |
| `test_missing_bubblewrap_names_its_command` | `ID=ubuntu`; `ID=debian`; `ID=linuxmint` with `ID_LIKE="ubuntu debian"`; `ID=fedora`; no os-release file | cause `agent runs need bubblewrap, which isn't installed`; command `sudo apt install bubblewrap` for the first two, else none: only `ID` counts |
| `test_the_quick_check_looks_again_each_time` | the path missing, then there | refused, then supported |

Also `test_a_launch_without_hosts_reaches_none`: `LaunchRequest` without `hosts` has `[]`.

- [x] **Step 3: Implement** in `sandbox.py`: processor first, then WSL (`"microsoft"` in the lower-cased `platform.release()`), then `os.access("/usr/bin/bwrap", os.X_OK)`. Read os-release with `platform.freedesktop_os_release()`, whose `OSError` means no command.

- [x] **Step 4: Import contracts (criterion 26).** Write `test_a_service_importing_the_client_breaks_the_contract`, parametrized over `services/bridge/src/groundly_bridge` and `services/sandbox/src/groundly_sandbox` (a planted `_probe.py` with `import groundly_client`), and `test_a_module_importing_the_event_hub_breaks_the_contract` (planted in `groundly_server/modules/runs/_probe.py`: `import groundly_server.infra.events`), each in the pattern of the file's other tests and naming the broken contract. Watch them fail. Then add `groundly_bridge` and `groundly_sandbox` to `source_modules` of "The public HTTP client belongs on the consumer side", and `groundly_server.infra.events` to `forbidden_modules` of "Adapters and infrastructure are wired only by the composition root".

- [x] **Step 5: An unreadable `sources.toml` (criterion 27).** Write `test_an_unreadable_sources_file_fails_the_run_and_starts_no_agent` in `tests/integration/test_runs.py` with `run_core`: a course `demo`, a second subject `other` whose `sources.toml` is damaged after indexing, parametrized as malformed (`[[sources]\n`) and as mode `000` (skipped for root). Start a map run for `demo`. The job is `failed`, its `error` holds the path of `other`'s `sources.toml`, `rc.seen` is empty and the sandbox's `/health` lists nothing working. This describes what the code does today. If a case fails, fix the cause where the file is read.

- [x] **Step 6: Run and commit.** `uv run --locked pytest tests/contracts tests/architecture tests/integration/test_runs.py tests/server/test_system.py -q`

---

### Task 2: Path checks off the event loop, the overlap rule and a whole shutdown

**Files:**
- Create: `services/sandbox/src/groundly_sandbox/apart.py`
- Modify: `services/sandbox/src/groundly_sandbox/policy.py`, `services/sandbox/src/groundly_sandbox/app.py`
- Test: `tests/sandbox/test_policy.py`, `tests/sandbox/test_app.py`

**Interfaces:**
- Consumes: Task 1's `LaunchRequest`.
- Produces:
  - `apart.apart(work: Callable[[], T], seconds: float) -> T` (async): runs `work` in a new daemon thread, never the loop's default pool, and raises `TimeoutError` after `seconds`. The thread is left behind; its late result or error is dropped, also when the loop has closed.
  - `policy.check(request, home, closed, note=…)`, `policy.seatbelt_profile(request, home, folder, note=…)`, where `note: Callable[[str], None]` is told each path, as the request or the service spells it, before anything looks at it on disk. The default does nothing.
  - `policy.linux(request: LaunchRequest, closed: Sequence[Path], opened: Sequence[str], note=…) -> None`, raises `Refused`. `opened` is what the service opens by itself.
  - `create_app(..., path_limit: float = 10.0)`.

- [x] **Step 1: Failing tests for the overlap rule** (criterion 11's rule; Task 8 proves the job's error). In `test_policy.py`, calling `policy.linux` on any platform:
  - `test_a_closed_folder_and_an_opened_path_may_not_contain_one_another`, parametrized: the closed folder inside the read path; the read path inside the closed folder; both the same; the read path a link into the closed folder; the closed folder itself given as a link; the closed folder inside a path of `opened`. Each case runs twice, with the folder in `closed` and with it in `request.deny`. It raises `Refused`, and the message starts with the closed folder as given and then names the opened path.
  - `test_the_closed_folder_is_named_within_two_hundred_characters`: with a 150-character closed folder and a 150-character opened path, the first 200 characters hold the whole closed folder.
  - `test_linux_opens_nothing_for_writing`: any `write` entry is refused, naming it.
  - `test_folders_side_by_side_are_allowed`, also for names where one is a prefix of the other (`/a/course`, `/a/course-2`).

  The sentence is `{closed} must stay closed to a run, but the run would open {opened}`.

- [x] **Step 2: Implement `policy.linux`** with `_real` and `_within`. `closing` still adds the closed folders to `deny`; on macOS an overlap stays allowed and denied last, as `test_a_denied_folder_inside_an_allowance_is_denied_and_not_refused` says.

- [x] **Step 3: Failing tests for a folder that hangs (criterion 25).** In `test_app.py`, with the unconfined stand-in, `path_limit=0.2` and `policy._real` patched to block on one folder until the test ends. The app gets that folder as `closed`, because `check` resolves those with the stand-in too:
  - `test_a_folder_that_hangs_fails_the_launch_and_names_it`: a run launched before the patch still works. Then make 40 launches, more than the default pool has threads. Each answers `503` with a detail that starts with the folder; the ones after the first take under 0.1 s each. `/health` answers within 0.5 s, `DELETE` of the working run returns `204` and its process is gone. No `groundly-run-` folder is left in a temp folder of the test's own (patch `tempfile.tempdir`).
  - `test_launches_work_again_once_the_folder_answers`: after the block is released, a launch succeeds.
  - In `test_policy.py`, `test_each_path_is_noted_before_it_is_looked_at`: with `_real` recording its calls, `check`, `linux` and `seatbelt_profile` note every closed, denied and read path before `_real` gets it. Linked folders reach the service as `deny`, which only the last two resolve.

- [x] **Step 4: Implement.** In `app.py`, `check`, `closing` and the building of the command run as one function inside `apart`. A small class keeps the noted path and whether its thread still hangs. While one does, a launch is refused at once with the same sentence, `{path}: this folder did not answer within 10 seconds, so no run can start`. Create the run's folder before the check and remove it on every failure. Nothing the thread does may change state, because it can finish long after its launch was refused.

- [x] **Step 5: Failing test for shutdown (criterion 24).** `test_one_failing_cleanup_does_not_cut_short_the_others`: three working sandboxes; the first one's `kill` is patched to raise. Leaving the lifespan ends the other two and removes their folders, and the log holds the error's type and no path. Then gather with `return_exceptions=True` and log each error's type name.

- [x] **Step 6: Run.** `uv run --locked pytest tests/sandbox -q -m "not slow"`, and the macOS sandbox tests on the Mac. Commit.

---

### Task 3: The bubblewrap sandbox

**Files:**
- Create: `services/sandbox/src/groundly_sandbox/seccomp.py`, `stub.py`, `bubblewrap.py`; `tests/sandbox/linux.py`, `tests/sandbox/test_bubblewrap.py`
- Modify: `services/sandbox/src/groundly_sandbox/app.py`

**Interfaces:**
- Consumes: `policy.linux`, `policy._links`, `policy._real`, `policy.environment(request, folder)`, `apart`.
- Produces:
  - `seccomp.program(machine: str) -> bytes`, for `"x86_64"` and `"aarch64"`.
  - `bubblewrap.BWRAP = "/usr/bin/bwrap"`; `bubblewrap.opened() -> list[str]`: what the sandbox opens whatever the launch asks (`/usr`, the `/bin`-like folders that are not links, the `/etc` parts, the stub's Python).
  - `bubblewrap.OPTIONS: tuple[str, ...]`: part 1 below without its descriptor. `bubblewrap.mounts(request: LaunchRequest, folder: Path, note=…) -> list[str]`: parts 2 to 8 without `--seccomp`. It looks at the disk, so it runs in `apart`.
  - `bubblewrap.start(mounts: list[str], argv: list[str], folder: Path, env: dict[str, str], limit: float = 10.0) -> Bubble` (async) opens the descriptors and puts the whole command together. `Bubble.end()` is async; `Bubble` holds the bwrap process, the pidfd of the namespace's first process, the listener and the run's folder. `bubblewrap.Failed(RuntimeError)` carries bubblewrap's first error line without its `bwrap: `.
  - On Linux without `confine`, `POST /sandboxes` uses this path. `Launched.folder` is `<run folder>/work`; `Launched.socket` is `<run folder>/mcp.sock`. A `Failed` answers `503`: `the sandbox could not start: {line}`.
  - `tests/sandbox/linux.py`: `sandbox(**create_app arguments)`, `launch`, `finish`, `python(client, code, **launch fields)`, in the shape of `test_seatbelt.py`'s helpers, and `unconfined(code) -> str`, which runs the same code outside.

**The command line**, in this order. It ran on Ubuntu 24.04 and 26.04 and Debian 12 and 13:

1. `--unshare-user --unshare-pid --unshare-ipc --unshare-uts --unshare-cgroup-try --unshare-net --die-with-parent --cap-drop ALL --disable-userns --json-status-fd N`
2. `--ro-bind /usr /usr`; `/bin`, `/sbin`, `/lib`, `/lib64` as `--symlink` with the host's own target where the host has a link, else `--ro-bind` if the folder exists.
3. `--ro-bind-try` for `/etc/ssl`, `/etc/pki`, `/etc/ca-certificates`, `/etc/passwd`, `/etc/group`, `/etc/nsswitch.conf`, `/etc/localtime`, `/etc/ld.so.cache`, `/etc/alternatives`, `/etc/claude-code`.
4. `--proc /proc --dev /dev`, `--size 67108864 --tmpfs /dev/shm`, `--remount-ro /dev`, `--size 67108864 --tmpfs /tmp`. All in-memory folders come before the opened paths.
5. `--ro-bind <run folder> <run folder>`, `--size 268435456 --tmpfs <run folder>/work`.
6. The real path of each `read` entry and of the stub's Python, sorted, without those inside `/usr` or inside one already opened: `--ro-bind-try P P`. A missing file is no error.
7. Each link that `policy._links` yields for `argv[0]` and every `read` entry, unless it lies in `/usr`, in an opened path, or was made in 2: `--symlink <its own target> <link>`.
8. `--remount-ro /`, `--chdir <run folder>/work`, `--seccomp N`.
9. `-- <stub's Python> -I -c <source of stub.py> <control descriptor> <argv…>`. The Python is `os.path.realpath(sys.executable)`, opened as `os.path.realpath(sys.base_prefix)`.

**The filter**, classic BPF of `struct.pack("<HBBI", …)` instructions, handed over in a `memfd`:

| Order | Rule | Answer |
| --- | --- | --- |
| 1 | Architecture is not this one's (`0xC000003E` x86-64, `0xC00000B7` arm64) | `EPERM` |
| 2 | x86-64 only: number ≥ `0x40000000` (x32) | `EPERM` |
| 3 | A number below | `ENOSYS`, which differs from the kernel's own refusals |
| 4 | `socket`, `socketpair` with a family other than 1, 2, 10, 16 (low 32 bits of the first argument) | `EAFNOSUPPORT` |
| 5 | Everything else | allowed |

| Calls | x86-64 | arm64 |
| --- | --- | --- |
| `add_key`, `request_key`, `keyctl` | 248, 249, 250 | 217, 218, 219 |
| `ptrace`, `process_vm_readv`, `process_vm_writev`, `kcmp`, `pidfd_getfd` | 101, 310, 311, 312, 438 | 117, 270, 271, 272, 438 |
| `bpf`, `perf_event_open`, `userfaultfd` | 321, 298, 323 | 280, 241, 282 |
| `io_uring_setup`, `_enter`, `_register` | 425, 426, 427 | 425, 426, 427 |
| `mount`, `umount2`, `pivot_root` | 165, 166, 155 | 40, 39, 41 |
| `open_tree`, `move_mount`, `fsopen`, `fsconfig`, `fsmount`, `fspick`, `mount_setattr`, `open_tree_attr` | 428–433, 442, 467 | 428–433, 442, 467 |
| `socket`, `socketpair` | 41, 53 | 198, 199 |

`unshare` and `setns` are not in it: `--disable-userns` closes them, and criterion 10 tests that option.

**The stub**, standard library only: open a listener on `127.0.0.1:0` with a backlog of 64; send it over the control socket; wait for one byte and exit if the socket closes first; set `RLIMIT_CORE` to exactly `(1, 1)`, and exit if that fails; set `HTTPS_PROXY=http://127.0.0.1:<port>`; point descriptor 2 at `/dev/null`; close every descriptor from 3 up; `os.execv` the agent.

**A start and an end.**
- The run's folder is `mkdtemp(prefix="groundly-run-", dir="/var/tmp")` with an empty `work` in it. `policy.environment` gets `<run folder>/work`, so `TMPDIR` and every `{folder}` lie there; `mounts` and `start` get the run folder.
- If the service's own hard core limit is 0, no run can set it to 1. `start` then raises `Failed("core dumps are limited to 0 here, and a run needs a limit of 1")` before it starts anything. It never runs with 0. The trial of Task 5 goes the same way, so the page names it.
- Start bwrap with `asyncio.create_subprocess_exec` **on the loop's own thread**, never in another: `--die-with-parent` follows the thread that forked.
- Its stderr is a pipe that is read only until the start ends and stays open until the run ends, so that nothing the agent writes can enter it.
- `child-pid` in the status names the namespace's first process. Open its pidfd at once, then check that its parent is still this bwrap; otherwise the start failed.
- The start is done when the listener has arrived. If bwrap ends first, or 10 s pass, or the request is cancelled: end everything, remove the folder, raise `Failed` with the first line, with `it did not start within 10 seconds`, or with `it ended without a message` if it wrote nothing. An `OSError` on the way, such as a full `/var/tmp`, becomes `Failed` with its `strerror`, never its path.
- Until Task 4, the service answers the stub, closes its copy of the listener and serves nothing.
- `Bubble.end()`: `signal.pidfd_send_signal(…, SIGKILL)`; wait until the pidfd is readable, which the kernel reports once the namespace is empty; wait for bwrap; close what is held; remove the folder in the default pool. It can be called twice. There is no `SIGTERM` first. `follow` calls it too when the agent exits by itself, before it reports the exit code. The unconfined stand-in keeps 8a's ending and layout on every platform.

- [x] **Step 1: Write the failing tests** in `tests/sandbox/test_bubblewrap.py`. A control is the same probe through `unconfined`, unless another is named. A test that makes bubblewrap fail (`BWRAP`, the core limit, a cancelled request) passes `supported=SandboxSupport(supported=True, cause=None)`: otherwise Task 5's trial fails first and the launch under test never starts.

| Criterion | Test | Asserts |
| --- | --- | --- |
| 1 | `test_nothing_of_the_students_exists_inside` | A file in the closed home, in a linked folder, in the user's home and in the host's `/tmp`, another running sandbox's `mcp.sock` and work folder, and `/run`: each `FileNotFoundError` inside, readable outside |
| 2 | `test_writes_go_only_to_memory_and_stop_at_their_size` | Writing in `/`, `/dev`, `/etc`, `/usr`, an opened folder and the run's folder fails. So do writing an opened file and replacing it by a rename, and the host's copy is unchanged: the student's sign-in is opened this way. The three folders take 256, 64 and 64 MB, then `ENOSPC`. After the run neither the marker's name nor the run's folder is on the host |
| 3 (addresses) | `test_no_listener_of_this_computer_is_reached` | TCP listeners on `127.0.0.1`, `::1` and the computer's own address, tried also as `0.0.0.0`, `::ffff:127.0.0.1` and `::ffff:<own>`, and an abstract unix socket: each listener's record stays empty. The control appears in every record |
| 4 | `test_nothing_outside_connects_to_a_port_inside` | The command listens on `0.0.0.0` and prints its port; `127.0.0.1` and the own address refuse it. Unconfined, both connect |
| 7 | `test_the_runs_socket_is_reached_and_cannot_be_replaced` | A server bound at `Launched.socket` after the launch gets the command's bytes; unlink, rename and a new bind in its place fail; the server still answers |
| 8 | `test_each_refused_call_answers_not_implemented` | One case per number above, by `ctypes` `syscall`. The control is the same sandbox with `seccomp.program` patched to a filter that allows everything, and must answer something else. One that answers `ENOSYS` there too doesn't exist in this kernel: print it as not proven |
| 8 | `test_each_refused_family_fails` | Families 38, 40, 17 and 31, through `socket` and `socketpair`: `EAFNOSUPPORT`. Family and type are chosen so that the control answers otherwise; a family this kernel lacks is printed as not proven. 1, 2, 10 and 16 open |
| 8 | `test_other_calling_conventions_are_refused` | On x86-64: `getpid` through `int 0x80`, by the machine code `53 b8 14 00 00 00 cd 80 5b c3` in an executable mapping, and `syscall(0x40000000 + 39)`: both `-EPERM`. The control answers a pid and `ENOSYS`. On arm64: a minimal 32-bit ARM ELF, written by the test, that exits with `getpid`'s result; if it can't be run unconfined, print it as not run |
| 9 | `test_a_crash_leaves_no_dump` | Skipped unless `/proc/sys/kernel/core_pattern` names `systemd-coredump`. A Python child that aborts adds a file to `/var/lib/systemd/coredump` within 15 s when unconfined; confined, none for that process name after the same wait |
| 9 | `test_a_core_limit_of_zero_starts_nothing` | A process of the test's own sets its hard limit to 0 and asks for a launch: `503` with the sentence, no process, no folder. In a normal launch the command reads `(1, 1)` |
| 10 | `test_a_run_has_namespaces_of_its_own` | The `user`, `pid`, `net`, `ipc` and `uts` links in `/proc/self/ns` differ from the host's, and a SysV shared memory segment made by the test isn't found by its key. Unconfined, the links are the same and the segment is found |
| 10 | `test_a_command_holds_no_rights_and_no_descriptors` | `CapEff`, `CapPrm` and `CapBnd` are 0; `unshare(CLONE_NEWUSER)` fails, and works in the same sandbox without `--disable-userns` (patch `OPTIONS`); descriptors are exactly 0, 1, 2; `/proc` shows only the run's own processes; the environment's names are 8a's allowlist, the launch's own, `TMPDIR`, `HTTPS_PROXY`, `PWD` and `LC_CTYPE`, with canaries planted in the service's; `TMPDIR` and a launch variable of `{folder}/x` lie in `Launched.folder`, and the command can write to both |
| 11 | `test_a_launch_that_opens_too_much_is_refused` | `POST /sandboxes` with a write entry, with a read path inside a closed folder and with one that contains it: each refused with `policy.linux`'s sentence, no process, no folder |
| 12 | `test_stop_ends_a_hidden_process` | A command starts a child that detaches, takes a new session, goes to `/` and closes its output. When `DELETE` has returned, no process of the run is left, seen from the host by the children of bwrap listed before, and the folder is gone |
| 12 | `test_an_exit_ends_what_it_left_behind` | The same, when the command itself exits and nobody deletes |
| 12 | `test_a_killed_service_leaves_no_process` | `python -m groundly_sandbox` as a process, one run, `SIGKILL`: within 5 s no process of the run is left |
| 13 (start) | `test_a_bubblewrap_that_fails_gives_its_first_line` | `BWRAP` patched to a script that prints `bwrap: boom` and a second line, exit 1: `503` with `boom`, not the second line. A script that sleeps, with the limit patched to 0.5 s: `503`. A cancelled request. Each time no process and no folder is left |
| — | `test_error_output_goes_nowhere` | A command writes 1 MB with a canary to its error output and then finishes. The canary is in no log record of the service |
| 25 | `test_a_linked_folder_that_hangs_is_named` | `policy._real` patched to block on a folder in `deny`, `path_limit=0.2`: `503` that starts with the folder, no folder left |
| Review 1 | `test_programs_behind_links_start` | The venv's `python` through uv's version link; a program behind an absolute and a relative link and a linked parent folder: each starts under the name given |
| Review 3 | `test_a_missing_opened_file_is_no_error` | The launch succeeds and the file doesn't exist inside |
| — | `test_the_socket_path_is_short` | `Launched.socket` is under 100 bytes and in the folder above `Launched.folder` |

- [x] **Step 2: See them fail** with `tooling/linux.sh ubuntu:26.04 pytest tests/sandbox/test_bubblewrap.py -m slow -q`.
- [x] **Step 3: Implement `seccomp.py` and `stub.py`.**
- [x] **Step 4: Implement `bubblewrap.py` and its use in `app.py`.** On Linux the path check calls `policy.linux` before `policy.check`, with `bubblewrap.opened()`, and builds the mounts inside `apart`.
- [x] **Step 5: Run** the file on `ubuntu:26.04` and `debian:12`, `uv run --locked pytest tests/sandbox -m "not slow" -q` on the Mac and in the container, and the macOS sandbox tests. Your report lists every probe printed as not proven. Commit.

---

### Task 4: The egress proxy and the host check

**Files:**
- Create: `services/sandbox/src/groundly_sandbox/proxy.py`; `tests/sandbox/test_proxy.py`, `tests/sandbox/test_egress.py`
- Modify: `services/sandbox/src/groundly_sandbox/app.py`, `bubblewrap.py`

**Interfaces:**
- Consumes: `apart`, `Bubble.listener`, `LaunchRequest.hosts`.
- Produces:
  - `proxy.public(address: str) -> bool`.
  - `proxy.Proxy(hosts: Sequence[str], *, resolve: Resolve, connect: Connect)` with `check()`, `serve(listener: socket.socket)` and `close()`, all async. `Resolve = Callable[[str], list[str]]` is blocking; `Connect = Callable[[str], Awaitable[tuple[StreamReader, StreamWriter]]]` gets an IP address and connects to port 443. `check` raises `proxy.Unreachable(sentence)`.
  - `create_app(..., resolve: Resolve | None = None, connect: Connect | None = None)`. The defaults are `socket.getaddrinfo` and `asyncio.open_connection`.

**Rules:**
- `public`: `is_global`, not multicast, and the same for an IPv4 address embedded in an IPv4-mapped, 6to4 or NAT64 (`64:ff9b::/96`) one.
- A request passes only as `CONNECT <host>:443 HTTP/1.x` with a host in `hosts`, compared exactly. Everything else, a malformed or over-long head included, gets `403` and is closed. A head that takes over 10 s is closed.
- For a request that passes: look the name up once with `apart`, drop every address that isn't public, and try the rest in order, each for at most 3 s: an IPv6 address that never answers must leave time for IPv4. None left: `403`. Lookup failed or none connects, 10 s in all: `502`. Otherwise `200`, then bytes both ways; when either side ends, both close.
- Connections count from the moment they are accepted. The 33rd is closed at once, without a reply.
- The first request of a run refused for its host, port or address logs one warning, `a run asked for an address it may not reach`, with no name. Later ones log nothing, and a malformed or over-long head never does.
- `check()` connects once to each host by the same rules, 10 s for all of them, and closes. Its sentence is ``Groundly could not reach `<host>` from this computer``. If `HTTPS_PROXY` or `https_proxy` is set in the service's environment, add ` — it doesn't use the proxy set in HTTPS_PROXY yet`, with the variable that is set, and never its value, which can hold a password.
- Order of a launch: support, folder, path check, `check()`, bwrap, `serve`, then the answer to the stub. The worst case is about 31 s, under the bridge's 40 s. A stop during it still waits for the launch, as in 8a, so that the sandbox can be deleted: the job stays `cancelling` until then. An `Unreachable` answers `503` with its sentence.
- Hosts are looked up, checked and served only for a bubblewrap launch. On macOS and with a test's stand-in, `hosts` has no effect.
- `Bubble.end()` is followed by `Proxy.close()`, which closes the listener and every connection.

- [x] **Step 1: Failing tests on every platform**, `tests/sandbox/test_proxy.py`, on a loopback listener with a recording stand-in behind `connect`:
  - `test_public_addresses`, a table: `93.184.216.34` and `2606:2800:220:1::1` are; `127.0.0.1`, `10.0.0.1`, `169.254.169.254`, `100.64.0.1`, `224.0.0.1`, `0.0.0.0`, `::1`, `fe80::1`, `fd00::1`, `::ffff:10.0.0.1`, `2002:7f00:1::`, `64:ff9b::a00:1` are not.
  - `test_the_allowed_host_is_connected`: bytes arrive both ways, and `connect` got the address the lookup gave.
  - `test_everything_else_is_refused` (criterion 5): another name, a trailing dot, another case, another port, an IP address, `GET http://…`, a lookup that gives a private address, one that gives a private and then a public one. All but the last get `403` and the stand-in's record stays empty; the last connects to the public address only.
  - `test_the_name_is_looked_up_once_for_each_connection`: a lookup that answers public first and private second gives `200`, then `403`.
  - `test_an_unreachable_host_is_a_bad_gateway`, `test_the_second_address_is_tried`: the first refuses, or never answers with its limit patched to 0.3 s; both for a request and for `check()`.
  - `test_long_and_slow_heads_are_refused` (criterion 6), with the time limit patched to 0.3 s.
  - `test_the_thirty_third_connection_is_closed` (criterion 6): and after one of the 32 ends, a new one is served.
  - `test_a_refused_name_is_in_no_log` (criterion 6): a malformed head, then two refusals of a canary name, leave exactly one record, without it.
  - `test_the_check_names_the_host`: lookup fails, connection refused, lookup never answers (0.3 s limit), private address only: each raises the sentence. With `https_proxy=http://user:SECRET@proxy` set, the sentence names the variable and holds neither `SECRET` nor `proxy.`. Nothing uses `asyncio.to_thread` (patch it to raise).
  - `test_hosts_have_no_effect_without_bubblewrap`: a stand-in launch that names a host answers `201`, and neither `resolve` nor `connect` was called.
- [x] **Step 2: Implement `proxy.py`.**
- [x] **Step 3: Failing tests in the sandbox**, `tests/sandbox/test_egress.py`, marked for Linux, with `resolve` answering a public address and `connect` going to a stand-in on the host's loopback:
  - `test_a_run_reaches_only_its_host` (criterion 5): the command reads `HTTPS_PROXY` and tries the cases of `test_everything_else_is_refused`; the stand-in records the allowed one only. The lookup is public at launch and private later in one case.
  - `test_a_launch_that_names_no_host_reaches_none`: the same allowed name gets `403`.
  - `test_a_run_cannot_starve_the_service` (criterion 6): 32 silent connections, and a loop that keeps opening more. `/health` answers within 1 s and `DELETE` returns within 5 s.
  - `test_the_limits_hold_in_the_sandbox` (criterion 6): a head over 8 KB gets `403`; a head that never ends is closed, with the limit patched to 0.5 s; of 33 connections the last is closed at once; two refusals of a canary name leave one log record, without it.
  - `test_stop_closes_the_tunnel` (criterion 6): the stand-in sees its connection end after `DELETE`.
  - `test_a_launch_whose_host_is_unreachable_leaves_nothing` (criterion 13): refused, and never answering with the limit patched to 0.5 s. `503` with the sentence, no process, no folder, and bwrap was never started. It passes `supported=` as in Task 3, so no trial counts.
- [x] **Step 4: Wire it into `app.py`.**
- [x] **Step 5: Run** both files and `test_bubblewrap.py` on `ubuntu:26.04` and `debian:12`, and `uv run --locked pytest tests/sandbox -m "not slow" -q`. Commit.

---

### Task 5: The trial, and its cause on the page

**Files:**
- Create: `services/sandbox/src/groundly_sandbox/support.py`; `tests/sandbox/test_support.py`, `tests/sandbox/follow_commands.py`
- Modify: `services/sandbox/src/groundly_sandbox/app.py`; `apps/server/src/groundly_server/infra/sandbox.py`, `modules/runs/ports.py`, `modules/runs/application.py`, `modules/system/application.py`; `tests/runs.py`
- Test: `tests/server/test_run_handlers.py`, `tests/server/test_system.py`, `tests/integration/test_runs.py`

**Interfaces:**
- Consumes: `platform_support()`, `bubblewrap.mounts`, `bubblewrap.start`, `Bubble.end`, `bubblewrap.Failed`.
- Produces:
  - `support.explained(line: str) -> SandboxSupport`: the cause for bubblewrap's first error line.
  - `support.Support(trial: Callable[[], Awaitable[SandboxSupport]] | None, *, again: float = 5.0, wait: float = 0.3)` with async `begin()`, `now() -> SandboxSupport` and `close()`. `trial` is `None` on macOS.
  - `runs.ports.SandboxSupport.support() -> tuple[bool, str | None, str | None]`: supported, cause, install command.

**Rules:**
- `now()` asks `platform_support()` first, each time, and gives its answer if it is no. Otherwise it gives the last trial's. While that is no, or there was none yet, and at least 5 s have passed since the last one ended, it starts one and waits at most 0.3 s before it answers with what it knows: the new answer, or the last answer it gave. That can be the quick check's no with its command, when no trial has ended yet. It never says yes before a trial has. One trial at a time. A yes is kept.
- `begin()` is awaited in the lifespan before the service serves, so the first answer already knows; the supervisor allows a start 60 s. A trial is a launch of `/usr/bin/true` with the same policy, no reads and no hosts, ended after 10 s, and it leaves nothing. It says yes when the start is done and the command exits with 0. Every other end is a no with a cause: `explained` gets the `Failed` line, or `its test program failed` when the command exits otherwise. A failing trial never stops the service from starting.
- `/health` and `POST /sandboxes` use `now()`. A `supported=` given by a test is always the answer.
- `explained`, with the paths as module names that tests patch:

| Line and state | Cause | Command |
| --- | --- | --- |
| holds `loopback: Failed RTM_NEWADDR`, `/proc/sys/kernel/apparmor_restrict_unprivileged_userns` is `1`, `/etc/apparmor.d/bwrap-userns-restrict` missing | `Ubuntu's security settings block bubblewrap until its own profile is loaded` | `sudo apt install apparmor-profiles && sudo cp /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/ && sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict` |
| the same with the profile there | `a security profile on this computer blocks bubblewrap` | none |
| anything else, the 10 s included | `bubblewrap can't start here: <line>`, cut to 200 characters | none |

- [x] **Step 1: Failing tests**, `tests/sandbox/test_support.py`, on every platform with a fake `trial`: each row of `explained`; a `Failed` for a full `/var/tmp`, one without a message and a command that exits with 1 each give a no whose cause ends in its line, and the service starts; a yes is not tried again; a no is tried again only after `again`; two requests at once start one trial; a trial slower than `wait` answers with the last cause within 0.4 s, and the next request has the new answer; `test_installing_bubblewrap_counts_without_a_restart` (Review 5): the quick check says no at `begin()`, later yes, and `now()` then runs a trial. With a trial slower than `wait`, that answer is still the quick check's no with its command, and the next one is yes; a cancelled `now()` doesn't cancel the trial. For Linux, marked: `test_the_trial_leaves_nothing`, and `test_a_failing_trial_is_the_answer_of_health_and_of_a_launch` with `BWRAP` patched to the script that prints `bwrap: boom`.
- [x] **Step 2: Implement** `support.py` and its use in `app.py`.
- [x] **Step 3: Core, failing tests first.** `HttpSandbox.support()` returns three values, `_check_sandbox` raises `NoAgent(cause, install_command)`, `ListAgentsHandler` puts `exc.install_command` in the list.
  - In `test_run_handlers.py` the fake's answers become triples, and the list carries the command.
  - `run_core(no_sandbox=…)` takes a `SandboxSupport | None`; change its callers.
  - `test_each_cause_reaches_the_page_with_its_command` in `tests/integration/test_runs.py` (criterion 15): one case for each row of the spec's cause table. Each `SandboxSupport` comes from `platform_support()` or `explained()` with that state patched, not from a sentence typed in the test. `GET /api/runs/agents` and the `503` of `POST /api/subjects/demo/runs` both carry the cause and the command, or no command.
- [x] **Step 4: Status (criterion 17), failing tests first.** `_service` takes the quick cause, else `health.support.cause` when the seen health is a `SandboxHealth`, else the state's own. In `test_system.py`: `test_status_names_the_trials_cause_while_the_service_runs` (state `running` with the cause), and with the service stopped the quick cause is named and nothing starts (the existing test).
- [x] **Step 5: Write `tests/sandbox/follow_commands.py`**, run as `python -m tests.sandbox.follow_commands [--expect-profile]` and used only by CI. It starts `python -m groundly_sandbox` with a temporary `GROUNDLY_HOME` and asks `/health`. While the answer is no and has a command, it prints both, runs the command with `sh -c`, waits 5.5 s and asks **the same process** again, up to 3 times. It exits 1 unless the last answer is yes and, with `--expect-profile`, unless one cause was the profile row's (criterion 16).
- [x] **Step 6: Run** `uv run --locked pytest tests/sandbox tests/server tests/integration/test_runs.py tests/cli/test_cli.py -m "not slow" -q`; the marked tests and `python -m tests.sandbox.follow_commands` on `ubuntu:26.04` and `debian:12`. Commit.

---

### Task 6: The Claude profile on Linux

**Files:**
- Modify: `services/bridge/src/groundly_bridge/profiles.py`, `services/bridge/src/groundly_bridge/app.py`, `services/bridge/src/groundly_bridge/session.py`
- Modify: `tests/bridge/harness.py`: `Bridge.launched: list[LaunchRequest]`, which its sandbox's `confine` appends to
- Test: `tests/bridge/test_profiles.py`, `tests/bridge/test_app.py`, `tests/bridge/test_session.py`

**Interfaces:**
- Consumes: `LaunchRequest.hosts`.
- Produces:
  - `Launch` gains, last and with defaults, `hosts: tuple[str, ...] = ()` and `sign_in: SignIn | None = None`.
  - `SignIn(claude: str, folder: str)`, frozen: the student's installed program and the folder their sign-in is in. Task 7 uses it.
  - `claude_profile(platform: str = sys.platform) -> Profile`.
  - `profiles.short_env(path_env: str) -> dict[str, str]`: `HOME`, `USER`, `LOGNAME`, `LANG`, `LC_ALL`, `LC_CTYPE` as they are set, and `PATH`. The bridge's own commands get nothing else unless named.

**The Linux launch:**
- `argv` as on macOS. `write` is empty. `hosts` is `("api.anthropic.com",)`.
- `read`, exactly: the adapter's package, the `node` file itself, `_relay_reads()`, and `<config>/.credentials.json`, where `<config>` is `CLAUDE_CONFIG_DIR` or `~/.claude`. Not the installed `claude`, nothing else of the config folder.
- `env` as on macOS, but `CLAUDE_SECURESTORAGE_CONFIG_DIR` always names `<config>`, plus `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `ENABLE_CLAUDEAI_MCP_SERVERS=false`, `CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1`.
- `sign_in` is `claude` and `<config>`. The program is named as `shutil.which` found it, made absolute and not resolved: a version manager's link runs under its own name only.
- Node is found by `_node`, whose missing case keeps its sentence. Then, with links followed: the file starts with `\x7fELF`; its name is `node`, or `node-` and digits if it lies under `/usr` (elsewhere the link named `node` would be missing inside); it is not under `/nix` or `/home/linuxbrew`; `node --version` with `short_env`, no input and 5 s says major version 22 or more. Otherwise `Unavailable("Groundly can't use this Node.js — install version 22 or later with nvm or fnm")`. The version is remembered for a path, its modification time and its size.

- [x] **Step 1: Pin macOS.** Give the existing calls in `test_profiles.py` `platform="darwin"`, since these tests also run on Linux. Change nothing they assert.
- [x] **Step 2: Failing tests** (criteria 18 and 19), with `platform="linux"`. The stand-in for Node needs an ELF start and must answer `--version`, so patch the module's function that runs it, and test that function by itself with a script that records its environment:
  - `test_the_linux_launch_opens_exactly_what_it_names`: `argv`, `read`, `write`, `env`, `hosts` and `sign_in`, compared whole, with and without `CLAUDE_CONFIG_DIR`, one that ends in `/` included.
  - `test_these_nodes_are_accepted`: nvm's `versions/node/v22.1.0/bin/node`; fnm's multishell link to `node-versions/v24.0.0/installation/bin/node`; Debian's `/usr/bin/node`, as a plain file outside the adapter's prefix; Fedora's link to `node-22`, with the module's name for `/usr` patched to the test's folder.
  - `test_these_nodes_are_refused`: a link to a program named `volta-shim`; a script named `node`; a link to `node-22` outside `/usr`; a path under `/nix` and one under `/home/linuxbrew` (patch the resolved path); versions `v20.19.0` and `nonsense`; a program that never answers. Each has the sentence, and no command.
  - `test_claude_is_run_under_the_name_it_was_found`: a `claude` that links to a program named `mise` gives the link's path in `sign_in`.
  - `test_the_version_is_asked_once_for_one_file`: two resolves ask once; a changed file asks again.
  - `test_node_is_asked_with_a_short_environment`: a canary and an API key in the bridge's environment are not in the record.
- [x] **Step 3: Implement** the Linux profile beside `_claude`, sharing the search for `claude` and the adapter.
- [x] **Step 4: Off the loop.** `offered` and `profile.resolve` now start a program: call them in `asyncio.to_thread` from `GET /providers` and `POST /runs`. After the wait, `POST /runs` checks again that the run id is free. Test: `test_two_requests_for_one_run_start_it_once`, with a profile whose `resolve` takes 0.2 s: one `202`, one `409`, one sandbox. `session.py` sends `hosts`; test it with `Bridge.launched`.
- [x] **Step 5: Run** `uv run --locked pytest tests/bridge -q -m "not slow"` on the Mac and `tooling/linux.sh ubuntu:26.04 pytest tests/bridge -q -m "not slow"`, and the macOS sandbox tests. Commit.

---

### Task 7: The sign-in check

**Files:**
- Create: `services/bridge/src/groundly_bridge/signin.py`; `tests/bridge/test_signin.py`; `tooling/real_run.py`
- Modify: `services/bridge/src/groundly_bridge/session.py`, `app.py`, `__main__.py`

**Interfaces:**
- Consumes: `SignIn`, `Launch.sign_in`, `short_env`.
- Produces: `signin.Checks(*, answer: float = 20.0, limit: float = 90.0)` with async `check(sign_in: SignIn) -> None`, which raises `signin.NotSignedIn(sentence)`, and async `close(until: float) -> None`, a `time.monotonic()` moment. `create_app` makes one and takes `checks: Checks | None = None` for tests.

**The check:**
- Runs `[sign_in.claude, "auth", "status"]` in a new `mkdtemp(prefix="groundly-check-")`, which is its working folder, `TMPDIR` and `CLAUDE_CONFIG_DIR`. `CLAUDE_SECURESTORAGE_CONFIG_DIR` is `sign_in.folder`. Its environment is `short_env`, these and Task 6's three switches. No input; its error output is thrown away; at most 64 KB of its answer is kept.
- The answer is JSON whatever the exit code. Only `loggedIn` and `authMethod` are read, and the rest is dropped at once.

| Answer | Result |
| --- | --- |
| `loggedIn` true, `authMethod` `claude.ai` | go on |
| `loggedIn` false | 8a's `_SIGNED_OUT`, moved to where both files can use it |
| `loggedIn` true, any other `authMethod` | `Agent runs on Linux need a claude.ai sign-in` |
| not JSON, no such fields, can't be started, or nothing 20 s after the run asked, waiting for its turn included | `Claude's sign-in could not be checked` |

- One process at a time. A check that is still waiting when its run stops or times out never starts. One that has started is never cut short by a stop or by the 20 s: it runs on in a task of its own, the next check waits for it, and it is killed only 90 s after its start. The folder is removed when the process has ended, whatever the outcome.
- `Run._run` checks before `_launch`, if `launch.sign_in` is set. A stop ends the run at once, while the check goes on. After the check, nothing is launched if the run was decided.
- `_known(code, data)` answers -32000, when a check came before the launch, with ``Claude's sign-in was refused — start the run again; if that fails too, run `claude` in a terminal and sign in with /login``. Without one it keeps `_SIGNED_OUT`.
- **At service stop** no further check starts, and the one under way may finish until 4 s after the stop **began**; then it is killed. The lifespan starts up to 1 s later (`timeout_graceful_shutdown=1`), and Core kills the bridge after 5 s. So in `__main__.py` a `uvicorn.Server` subclass notes `time.monotonic()` in `app.state` in `handle_exit`, and the lifespan calls `close(noted + 4)`, or counts from now if nothing was noted. Runs are told to end first, as today. Then their tasks and `close` are awaited **together**, both until that moment: a run still in a slow launch must not use up the check's 4 s. Run tasks that are still going then are cancelled. A launch cut off this way is ended by the Sandbox service, which Core stops too; today the bridge is killed at that point.

- [x] **Step 1: Failing tests**, `tests/bridge/test_signin.py`, on every platform. The stand-in `claude` is a script that appends its environment, folder listing, start and end to a record at a path written into it, sleeps as told and prints what it is told. `Bridge.launched` records launches.
  - `test_what_the_check_gives_the_program` (20): the config folder is empty and not the student's, the sign-in folder is theirs, `ANTHROPIC_API_KEY`, `HTTPS_PROXY` and a canary from the bridge's environment are absent, the three switches are set, the arguments are `auth status`.
  - `test_the_folder_is_gone_after_every_outcome` (20): each row of the table, a stop, a killed one (`limit=0.5`) and a service stop.
  - `test_each_answer_ends_or_starts_the_run` (21): each row, the signed-out one with exit code 1. The run's cause is the sentence, and only the first row launches. `answer=0.5` for the slow one.
  - `test_the_email_address_goes_nowhere` (21): a canary address in the answer and on stderr is in no event, log record or stored span.
  - `test_two_runs_check_one_after_the_other` (22): the record's starts and ends don't overlap, and both launch.
  - `test_a_stop_during_the_check` (22): the run ends within 0.5 s as `stopped`, nothing is launched, and the record later holds the end.
  - `test_a_waiting_check_of_a_stopped_run_never_starts`.
  - `test_the_check_finishes_when_the_service_stops` (22): the bridge as a process, started by a script of the test's own that runs `groundly_bridge.__main__.main` with `create_app` bound to a test profile whose launch has a `sign_in`, and a check that takes 3 s. It needs no sandbox: that address leads nowhere. While an events request is held open, close the service's stdin. The record holds the end, the folder is gone and the service exits within 5 s. A second case, with a check of 30 s, also exits within 5 s, and its process and folder are gone. A third, with the 30 s check, does the same while another run's launch hangs: the sandbox address is then a listener that never answers.
  - `test_a_refused_sign_in_after_a_check` (23): `mode_error` and `prompt_error` with code -32000 give the new sentence with a check and 8a's without.
- [x] **Step 2: Implement.**
- [x] **Step 3: Write `tooling/real_run.py`**, for Linux only and never run by a test: it exits with a sentence on another system or without `claude`. `python tooling/real_run.py map write grade stop [--expired]`:
  - It starts Core with `groundly start`, a temporary `GROUNDLY_HOME`, a free port, `GROUNDLY_RAG_EMBEDDER=hash` and `GROUNDLY_RAG_EXTRACTOR` set to the absolute path of `tests/rag/stub_worker.py`, since extraction runs in a folder of its own, so that no model is downloaded, and stops it at the end.
  - Each flow gets a subject of its own with one short text file. For `write` and `grade` the script stores the topic, and for `grade` also a written question and an attempt, through `/mcp` and the page's routes, as `_mapped` and `_answered` in `tests/integration/test_runs.py` do. `stop` starts a map run and cancels it after its first finished tool call.
  - For each it prints the job's state, error, steps, gate writes and seconds, whether `sandbox.log` says that an address was refused, and for `stop` whether a process or a run folder is left.
  - `--expired` first asks `GET /api/runs/agents` and waits for the answer. That starts the Sandbox service, whose trial makes and removes a `groundly-run-` folder of its own; its yes is kept, so the next such folder is the run's. The script then sets `claudeAiOauth.expiresAt` in the credentials file to a minute ago, keeping the file's mode. It then watches the file and `/var/tmp`, and prints whether the stored time moved forward **before** the run's `groundly-run-` folder appeared. Only that proves the check renewed it. It prints no value of that file.
- [x] **Step 4: Run** `uv run --locked pytest tests/bridge -q -m "not slow"` on the Mac and on `ubuntu:26.04`. Commit.

---

### Task 8: Whole runs on Linux, and the CI job

**Files:**
- Create: `tests/e2e/test_linux_run.py`, `tests/linux_bridge.py`
- Modify: `tests/fake_agent.py`, `tests/runs.py`, `.github/workflows/ci.yml`

**Interfaces:**
- Consumes: everything above; `Machine`, `CORE`, `_wait`, `_family`, `_only`, `_none_left` of `tests/e2e/test_confined_run.py`, imported, not changed; the helpers of `tests/integration/test_runs.py`.
- Produces: the fake agent's script key `"report": true`: its summary is the JSON list of what `record_result` got, also without `FAKE_AGENT_RESULTS`. A summary holds 2,000 characters, and Core keeps none for a write run.

- [ ] **Gate: the real Claude. It needs Paul's yes, because it uses their account and quota.** The Ubuntu 26.04 container `p-u26` on Paul's Mac is signed in and has Claude and the adapter. Run:

```bash
CONTAINER=p-u26 CONTAINER_USER=t tooling/linux.sh ubuntu:26.04 python tooling/real_run.py map write grade stop
```

Look for: `map`, `write` and `grade` each show at least one finished tool call and no error about the sandbox, the sign-in or a connection; `write` stores questions and `grade` a review; `stop` ends as `cancelled` and leaves no process and no folder; no address was refused. The stand-in scorer may refuse a real map: a map run that called `submit_tree` and was refused by the gate passes this gate. If Claude needs a host, a path or a system call the sandbox refuses, stop and return `blocked` with what it was: the spec decides what a run may reach. If the container is missing or signed out, return `blocked`.

- [ ] **Step 1: The fake agent and `run_core` on Linux.** Add `report`. On Linux, `run_core(confined=True)` names no write path, opens the `agent` folder for reading and gives the agent only `FAKE_AGENT_SCRIPT`. The macOS launch stays as it is.
- [ ] **Step 2: Failing tests with Core in the test's process**, `tests/e2e/test_linux_run.py`, marked for Linux:
  - `test_the_fake_agent_completes_each_flow` (14): map, write, grade; the map, the question and the review are stored.
  - `test_an_agent_finds_nothing_of_the_students` (1): 8a's reads and a read of a file that the test puts in the user's home and removes, through `report`; the same script unconfined finds them. Leave out 8a's listing of the home: it exists inside as an empty parent of what is opened. Pass no `read=[courses]`, which Linux refuses.
  - `test_core_is_reached_only_through_the_socket` (3): the four spellings of loopback fail, and `outline` answers in the same run.
  - `test_a_linked_folder_inside_an_opened_one_is_refused_by_name` (11): `read=[courses]`; the job fails and its `error` holds the linked folder's path. Again with the read path a link to it.
  - `test_a_stopped_run_leaves_nothing` (12): cancel after the first finished step; none of the run's processes is left, and no new `/var/tmp/groundly-run-*`.
- [ ] **Step 3: Failing tests with every service as a process.** `tests/linux_bridge.py` runs `groundly_bridge.__main__.main` with `create_app` bound to one test profile: id `claude`, no hosts, no sign-in, no writes, `Machine`'s adapter as `argv`, its package and `_relay_reads()` for reading. The package's path comes in a variable of the script's own. The fixture patches `test_confined_run.CORE` to a start script that also replaces `groundly_server.__main__.bridge_supervisor` with one whose command is this file. Count run folders in `/var/tmp` as those that weren't there before.
  - `test_the_services_confine_what_they_start` (1, 3): the home's `jobs.db`, the course's file and Core's port are closed, through `report`.
  - `test_no_service_secret_is_inside` (10): neither the issued run token nor any `GROUNDLY_` name but the relay's socket is in the environment or arguments of the agent and its relay, read from the host while it runs.
  - `test_a_core_that_ends_leaves_nothing_running` (12): `SIGTERM` and `SIGKILL`; no process of bwrap, the agent or the relay is left. After `SIGTERM` no folder either.
- [ ] **Step 4: Run** `tooling/linux.sh ubuntu:26.04 pytest tests/e2e/test_linux_run.py -m slow -q` and the same on `debian:12`, `uv run --locked pytest tests/relay tests/bridge tests/integration/test_runs.py -m "not slow" -q`, and the macOS sandbox tests.
- [ ] **Step 5: The CI job.** Add to `.github/workflows/ci.yml`. It names files, because `tests/architecture/test_ci_matrix.py` allows each test folder one job.

```yaml
  linux-sandbox:
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-26.04, ubuntu-26.04-arm, ubuntu-24.04, ubuntu-24.04-arm]
    runs-on: ${{ matrix.os }}
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
        with:
          enable-cache: true
      - run: uv sync --locked
      - uses: actions/cache@v4
        with:
          path: ~/.cache/groundly-tests
          key: models-${{ runner.os }}-${{ hashFiles('services/rag/src/groundly_rag/models/catalog.py') }}
          restore-keys: |
            models-${{ runner.os }}-
      # The crash test needs this crash handler, and is skipped without it.
      - run: grep systemd-coredump /proc/sys/kernel/core_pattern
      - run: |
          echo 'APT::Get::Assume-Yes "true";' | sudo tee /etc/apt/apt.conf.d/90assume-yes
          sudo apt-get update -qq
      # Runs each command the page shows, on Ubuntu's stock security settings.
      - run: uv run --locked python -m tests.sandbox.follow_commands ${{ startsWith(matrix.os, 'ubuntu-24.04') && '--expect-profile' || '' }}
      - run: >-
          uv run --locked pytest -m slow -q -rs
          tests/sandbox/test_bubblewrap.py
          tests/sandbox/test_egress.py
          tests/sandbox/test_support.py
          tests/e2e/test_linux_run.py
```

Run `uv run --locked pytest tests/architecture -q`. The job itself first runs in the PR. Commit.

---

### Task 9: The documents

**Files:**
- Modify: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`, `docs/v2/architecture-map.md`, `docs/v2/parity.md`, `README.md`, `docs/superpowers/specs/2026-12-21-v2-phase-8a-agent-runs-design.md`, `services/sandbox/src/groundly_sandbox/app.py` (one comment)

Criterion 29. The approved spec's commit already changed `.claude/rules/architecture.md` (agents and bridge bullets), the architecture spec's paragraph on the two services, and 8a's criterion 31 and risks. Check these against what was built and correct only what differs.

- [ ] **Step 1: Architecture spec and rule.** The platforms are named: Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 once its own bubblewrap profile is loaded, on x86-64 and arm64; not WSL. The mapping row "Agent sandbox (new)" says that Linux is built. The roadmap's text on Phase 8 in parts no longer says that runs are unavailable on Linux.
- [ ] **Step 2: Architecture map.** The legend says that 8c is built, the two rows and the 8c line of the phase table link the spec, and the diagrams mark the Linux sandbox and the proxy as built. The sandbox row names the platforms of Step 1. If 8d has landed, keep its text.
- [ ] **Step 3: Parity.** The row `POST /api/subjects/{subject}/runs` names the platforms of Step 1, says that runs are unavailable on Windows, WSL and a Linux computer where bubblewrap can't start, and names `tests/e2e/test_linux_run.py::test_the_fake_agent_completes_each_flow` with its other tests.
- [ ] **Step 4: README.** One short paragraph: agent runs work on macOS and on the Linux systems above, need a claude.ai sign-in and Node.js 22 or later there, and are not available on Windows or WSL.
- [ ] **Step 5: `_kill_inside`.** Its `ponytail:` comment names both limits of issue 78, as the 8a spec's risks give them, and says that Linux doesn't use it.
- [ ] **Step 6: The whole suite.** `uv run --locked pytest -m "not slow" -q`, split by folder and run side by side, then the macOS sandbox tests, and all marked Linux tests on `ubuntu:26.04` and `debian:12`. `uv run --locked python -m tooling.export_openapi` leaves no change. Commit.

---

## Acceptance map

| Criteria | Task | Where proven |
| --- | --- | --- |
| 1, 2, 4, 7, 8, 9, 10 | 3 | `tests/sandbox/test_bubblewrap.py`; 1 and 10 again in 8 |
| 3 | 3, 8 | `test_no_listener_of_this_computer_is_reached`, `test_core_is_reached_only_through_the_socket` |
| 5, 6 | 4 | `tests/sandbox/test_proxy.py`, `tests/sandbox/test_egress.py` |
| 11 | 2, 3, 8 | `tests/sandbox/test_policy.py`, `test_a_launch_that_opens_too_much_is_refused`, `test_a_linked_folder_inside_an_opened_one_is_refused_by_name` |
| 12 | 3, 8 | the three `test_bubblewrap.py` tests, `test_a_core_that_ends_leaves_nothing_running` |
| 13 | 3, 4 | `test_a_bubblewrap_that_fails_gives_its_first_line`, `test_a_launch_whose_host_is_unreachable_leaves_nothing` |
| 14 | 8 | `test_the_fake_agent_completes_each_flow` |
| 15, 17 | 5 | `test_each_cause_reaches_the_page_with_its_command`, `tests/server/test_system.py` |
| 16 | 5, 8 | `tests/sandbox/follow_commands.py` in the CI job, on 24.04 |
| 18, 19 | 6 | `tests/bridge/test_profiles.py` |
| 20–23 | 7 | `tests/bridge/test_signin.py` |
| 24, 25 | 2, 3 | `tests/sandbox/test_app.py`, `test_a_linked_folder_that_hangs_is_named` |
| 26, 27 | 1 | `tests/architecture/test_import_contracts.py`, `tests/integration/test_runs.py` |
| 28 | 2, 3, 6, 8 | the unchanged macOS files |
| 29 | 9 | the documents |
