# Groundly v2 Phase 8c — Agent runs on Linux

**Design approved · 24 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 8a](2026-12-21-v2-phase-8a-agent-runs-design.md) · [Parity matrix](../../v2/parity.md)

## Intent and scope

The three run buttons work on Linux with the promise they have on macOS: the student's own Claude does the chore, reads nothing of theirs and writes only through the gates. The Sandbox service gains a second way to confine a command, bubblewrap with an egress proxy. The bridge's Claude profile learns where Linux keeps the sign-in.

| In 8c | Not in 8c |
| --- | --- |
| The Linux sandbox: files, network, system calls, limits, Stop | Any change to the page or the public API |
| The egress proxy | The proxies some universities and companies require: [Later](#later) |
| Whether this computer can sandbox, with the cause and the command that fixes it | WSL2, refused with its cause |
| The Claude profile on Linux, with a sign-in check before each run | Other agents: 8b |
| Five leftovers of 8a, [listed below](#leftovers-of-8a) | The macOS half of [issue 78](https://github.com/paulhondola/groundly/issues/78) |

**Platforms.** Supported: Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 after the `sudo` commands the page shows (one, or two where bubblewrap is missing), on x86-64 and arm64. Runs need a claude.ai sign-in and Node.js 22 or later. Fedora and Arch are expected to work and are not tested. Ubuntu 22.04 and RHEL 9 ship a bubblewrap too old for this policy.

## What was checked first

A throwaway prototype ran the real bridge, relay, adapter 0.115.1 and the Claude Code 2.1.337 it bundles. It had no address rule, no connection check before a launch and no limits in the proxy. The scripts are not in the repository.

| Where | What ran |
| --- | --- |
| Containers on an Apple M1 Pro, kernel 6.18: Ubuntu 26.04 and 24.04, Debian 12 and 13 | The policy, and a whole run with a made-up login against stand-in servers |
| The same, Fedora 45 | The policy only |
| GitHub's runners with Ubuntu's stock security settings: 26.04 on x86-64 and arm64, 24.04 on x86-64 | The policy and the same whole run |
| The Ubuntu 26.04 container with a real login | Four runs. Three completed. The one whose login was renewed midway failed. |

| Doubt | Result | Consequence |
| --- | --- | --- |
| Does bubblewrap start on a stock Ubuntu? | On 26.04 yes. On 24.04 no: `loopback: Failed RTM_NEWADDR`, until the profile in Ubuntu's own `apparmor-profiles` package is loaded. On 26.04 a second profile for the same program breaks it. | Support is decided by a trial launch, never from the version. The 24.04 command is offered only where the profile is missing. |
| Can the network be closed and Claude still work? | Yes. In its own network namespace, with a proxy that allows one host, a run asked only for `api.anthropic.com:443`. Host listeners on loopback, on the computer's own address and on an abstract socket saw nothing; the same probe unconfined reached all of them. | An egress proxy, and one allowed host. |
| Does the proxy need a process inside the sandbox? | No. A stub inside opens the loopback listener, hands it to the Sandbox service and becomes the agent. | The proxy runs in the service. |
| What do namespaces leave open? | The login session's key store, the channel to a virtual machine's host, the kernel's crypto sockets and io_uring all opened. A unix socket inside an opened folder was reachable. | A system-call filter closes the first four. The last is a [risk](#risks-accepted). |
| Does the filter hold for 32-bit calls? | Yes for i386: `int 0x80` reached the crypto socket on x86-64 without it and failed with it. x32 and 32-bit ARM were not tried. | The filter refuses every other call convention. |
| Does Stop end everything? | Yes. Killing the namespace's first process ended all of it in under 15 ms. 150 kills during start-up left nothing, and neither did killing the service, also not a detached child. | Stop on Linux kills the namespace. |
| Does the sign-in work read-only? | Yes while it is valid. Claude then neither renews nor saves it, so a run can't damage it. One the provider no longer accepts makes the run fail. | The file is opened read-only, and renewed before the run by the student's own Claude. |
| Does `claude auth status` renew it? | Only when it starts with an empty config folder. With the student's usual one it answers from a cached profile and contacts nobody. With an empty one it renewed the real login in 0.7 s; a valid one takes 0.1 s. Tried with 2.1.337 only. | The check always gets an empty config folder. |
| What if the login is renewed during a run? | The provider refuses the old token at once and the run fails. | A sentence of its own, and a [risk](#risks-accepted). |
| What does it cost? | 2 to 29 ms to start the sandbox, 490 to 550 MB for a run. | As on macOS. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Sandbox | The distribution's `/usr/bin/bwrap`. It confines the student's own installed agent, needs no daemon, and Ubuntu's security profile names exactly this path. | Containers: another agent, another login and a daemon. Landlock alone: no way to filter by host or to end a process tree. A bundled bubblewrap: refused by Ubuntu's profile. |
| Files | The root starts empty and only named paths are mounted. What nobody named doesn't exist. | The whole disk read-only with folders masked: a new private folder is open until someone masks it. |
| Network | Its own network namespace, and a proxy in the Sandbox service that allows the hosts the profile names. | An open internet, as on macOS: Linux can do better at little cost. |
| Sign-in | The student's own credentials file, read-only, renewed before the run by the student's own Claude outside the sandbox. | A separate login for runs: a second sign-in to explain. Writable: a run could sign the student out or swap their account. |
| Work space | In memory, with fixed sizes. Nothing a run writes reaches the disk. | A folder on disk, as on macOS: the leftovers of issue 78. |
| Overlapping folders | A launch is refused when what it opens and a closed folder contain one another. | Hiding the closed folder inside the open one: one missed spelling opens it. |

## The sandbox on Linux

The service's routes don't change. Three private models do: `LaunchRequest` gains `hosts`, the names a run may reach; `SandboxSupport` gains `install_command`; and `Launched.socket` is a path of its own, no longer always inside `folder`. On macOS `hosts` has no effect, because Seatbelt can't filter by name.

### Files

| Path in the sandbox | What it is |
| --- | --- |
| `/usr`, with `/bin`, `/sbin`, `/lib`, `/lib64` as the system has them | Read-only |
| From `/etc`: certificates, `passwd`, `group`, `nsswitch.conf`, `localtime`, `ld.so.cache`, `alternatives`, and `claude-code` for settings an administrator manages | Read-only, each only if it exists |
| The paths the launch names | Read-only, at their real path, with every link that leads there made again |
| The Python that runs the stub | Read-only |
| `/proc`, `/dev` | Of the sandbox's own namespace; `/dev` is read-only |
| The run's folder, made in the host's `/var/tmp` | Read-only. It holds the run's socket. |
| `work` in the run's folder: the working folder, `TMPDIR` and `{folder}` | In memory, 256 MB |
| `/tmp`, `/dev/shm` | In memory, 64 MB each |
| Everything else | Doesn't exist |

- `Launched.folder` is the `work` folder and `Launched.socket` is `mcp.sock` in the folder above it, so a run can neither replace nor remove its socket.
- On Linux a launch that asks to write anywhere is refused. No profile needs it.
- The in-memory folders start empty at each launch and are mounted before the opened paths. No mount point is created through a link or in a host folder a run could have changed (CVE-2026-87766, still open on Ubuntu).
- A launch is refused, naming the closed folder first and then the opened path, because the bridge keeps only 200 characters, when anything it opens, `/usr` and `/etc` parts included, contains a closed folder or lies inside one. Closed folders are the Groundly home and every linked folder, as in 8a. The checks 8a makes on a launch stay.

### Network

The sandbox has its own network namespace with only a loopback. The stub opens a listener there and sends it to the service over an inherited socket pair. It waits for the service's answer and exits if the pair closes first. Then it closes the pair and the listener, sets `HTTPS_PROXY`, points its error output at `/dev/null` and replaces itself with the agent. The service answers on that listener from outside.

- Only `CONNECT <host>:443` for a host the launch named passes, compared exactly. Everything else gets `403` at once.
- The service resolves the name once for each connection, drops every address that isn't public, and tries the rest in order.
- A request's head is limited to 8 KB and 10 seconds. A run has at most 32 connections, counted from when they are accepted; one more is closed at once. They all close with the run.
- Before it starts the agent, a launch connects once to each host it names, by the same address rule and within 10 seconds for all of them, lookups included. If one can't be reached, the launch fails with "Groundly could not reach `<host>` from this computer". If `HTTPS_PROXY` or `https_proxy` is set there, it adds that Groundly doesn't use that proxy yet.
- The first refused host of a run leaves one line in `sandbox.log`, without the name, which the agent wrote. Later ones leave none.

### What else a run can't do

- **System calls.** A filter allows sockets of four families (unix, IPv4, IPv6, netlink), for `socket` and `socketpair` alike. It refuses the key store, the calls that trace a process or read its memory, `bpf`, `perf`, `userfaultfd` and mounting. `io_uring` answers "not implemented", so programs fall back. Calls in another architecture's convention (i386 and x32 on x86-64, 32-bit ARM on arm64) are answered "not permitted".
- **Rights and processes.** No capabilities, no further user namespaces, its own process, IPC and host-name namespaces. It sees no process but its own.
- **Environment.** As in 8a: the short allowlist, and what the launch adds. The student's proxy variables aren't on it.
- **Core dumps** are off, through a core limit of exactly 1, soft and hard. The kernel ignores 0 when dumps go to a crash handler, as on Ubuntu, and the dump would leave the sandbox with the sign-in in it.

### Start and Stop

A launch answers only after the listener has arrived, so an answer means the confinement stands. If bubblewrap ends before that, or 10 seconds pass, the launch fails with bubblewrap's first error line and leaves nothing.

However a run ends, an exit it reports itself included, the service kills the first process of the run's process namespace, by a handle taken at start and never by number. The kernel then kills everything in it, whatever a process did to hide. The service waits until the kernel says the namespace is empty, closes the tunnels and removes the run's folder. There is no pause between asking and killing: a run holds nothing that needs saving. If the service itself is killed, the runs die with it.

This layout and this ending belong to the bubblewrap launch. A test's unconfined stand-in keeps 8a's on every platform.

## Whether this computer can sandbox

**Core's quick check** (`platform_support()`), used for status whether or not the service runs, starts no program: the platform, the processor, WSL, and whether `/usr/bin/bwrap` is there.

**The service's trial** starts `/usr/bin/true` with the launch's own policy, at service start. While the answer is no, it repeats on a request, at most every 5 seconds, so a fix counts without a restart. A trial is ended after 10 seconds. `/health` waits at most 0.3 seconds for a repeated one and then answers with the last cause. While the service runs, Core shows the trial's cause in status too.

| Found | Cause | Command shown |
| --- | --- | --- |
| No `/usr/bin/bwrap` | agent runs need bubblewrap, which isn't installed | `sudo apt install bubblewrap` on Debian and Ubuntu, otherwise none |
| Trial fails with `loopback: Failed RTM_NEWADDR`, Ubuntu restricts namespaces, and `/etc/apparmor.d/bwrap-userns-restrict` is missing | Ubuntu's security settings block bubblewrap until its own profile is loaded | One line that installs `apparmor-profiles`, copies that profile to `/etc/apparmor.d` and loads it |
| The same failure with the profile there | a security profile on this computer blocks bubblewrap | none |
| Trial fails otherwise | bubblewrap can't start here, with its first error line | none |
| WSL | agent runs aren't supported on WSL yet | none |
| Another processor | agent runs need an x86-64 or arm64 processor | none |
| Any other system | 8a's sentence, unchanged | none |

The page needs no change: it already shows an agent's cause and install command. 8d's status row reads "None on this computer" with the cause for what the quick check finds, and for what the trial finds while the service runs. 8c and 8d can land in either order.

## The Claude profile on Linux

**What it opens**, all read-only: the adapter's package, the `node` program itself, the relay's Python and code, and `.credentials.json` in `~/.claude` or the student's `CLAUDE_CONFIG_DIR`. Nothing else in the config folder, and not the installed `claude`, which the adapter doesn't run. It names one host, `api.anthropic.com`, and switches off Claude's optional traffic with `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `ENABLE_CLAUDEAI_MCP_SERVERS=false` and `CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1`. The rest is as on macOS, where nothing changes. The platform is a parameter of the profile, so its macOS launch stays tested on every system.

**Node.** The adapter needs version 22 or later. Supported: nvm, fnm and the system's packages, though of the supported systems only Ubuntu 26.04 packages one that new. After links are followed, the file must be a native program named `node` or `node-<major version>` (Fedora's name), not under `/nix` or `/home/linuxbrew`, and `node --version` must say 22 or later. Anything else, such as a Volta, asdf or mise shim for `node`, makes the agent unavailable with "Groundly can't use this Node.js — install version 22 or later with nvm or fnm". A shim in place of the adapter keeps 8a's sentence.

**The sign-in check.** Before each launch the bridge runs `claude auth status` with the student's installed `claude`, outside the sandbox, unless a run can use a reading's check (item 22). It opens no session, and it is how an expired login gets renewed. This and `node --version` are the only commands the bridge starts itself.

- It runs in an empty temporary folder that is also its `CLAUDE_CONFIG_DIR`, with `CLAUDE_SECURESTORAGE_CONFIG_DIR` at the student's own. So it renews when needed and loads none of their settings, hooks or MCP servers. The folder is removed afterwards.
- Its environment is a short allowlist with the same optional traffic switched off, so an API key in Core's environment doesn't count as a login.
- The bridge reads `loggedIn` and `authMethod` from the answer, whatever the exit code (it is 1 when signed out), and drops the rest, which holds the student's email address. Groundly never opens, copies or stores the credentials file.
- Nothing is launched unless the login is a `claude.ai` one. Signed out: 8a's sign-in sentence. Any other login: "Agent runs on Linux need a claude.ai sign-in". No usable answer in 20 seconds: "Claude's sign-in could not be checked".
- One check at a time. A stop ends the run at once, but neither a stop nor the 20 seconds kills the check: cutting off a renewal can sign the student out everywhere. It is left to finish, and killed only after 90 seconds. When the service stops, it starts no further check and waits up to 4 seconds for the one under way, within the 5 seconds Core allows.

**A sign-in refused after that check** reaches the bridge as error -32000, which 8a already maps. When a check came before the launch, the sentence is "Claude's sign-in was refused — start the run again; if that fails too, run `claude` in a terminal and sign in with /login". On macOS, which has no check, it stays as it is.

## Leftovers of 8a

1. The 8a spec's criterion 31, its risks and the comment in `_kill_inside` say what issue 78 found.
2. When the service stops, one run's failing cleanup doesn't cut short the others'.
3. The path checks of a launch run off the service's event loop and fail it after 10 seconds, naming the folder. A linked network folder that hangs then refuses new runs, while `/health`, Stop and working runs go on. The checks (on macOS the building of the profile too) and the proxy's lookups never use the threads Stop needs, and while one check still hangs, a further launch is refused at once with the same cause.
4. The import contracts name `groundly_bridge` and `groundly_sandbox` for the HTTP client, and `infra.events` for the composition root.
5. A test covers a `sources.toml` that can't be read: the run fails at its start, naming the file, and no agent is launched.

## Interfaces

| Where | Change |
| --- | --- |
| Public HTTP API, page, CLI, MCP | None |
| `groundly_contracts.sandbox` (private) | `LaunchRequest.hosts`, `SandboxSupport.install_command`, the meaning of `Launched.socket` |
| `runs` module | The sandbox's cause carries its install command into the agent list and the refusal, in the existing fields |
| `system` module | Status shows the trial's cause from the service's health |
| New in `services/sandbox` | The bubblewrap command line and filter, the stub, the egress proxy |
| Dependencies, databases | None |

## Acceptance

"In the sandbox" means a real one. Those tests run in a new CI job on `ubuntu-26.04`, `ubuntu-26.04-arm`, `ubuntu-24.04` and `ubuntu-24.04-arm`, on Ubuntu's stock settings. On 24.04 the job runs each command the page shows, in turn. The tests are skipped by platform only: on Linux without a working sandbox they fail.

As in 8a, no test needs Claude, an account or a network, and no setting turns the sandbox off. The service's name lookup and outgoing connection are arguments of `create_app`, as `confine` is today, and only test code passes others; the address rule judges what the lookup returned. The tests that start Core, the bridge and the sandbox as processes run in this job too. Their own start script, which already replaces a class in Core, also replaces the command that starts the bridge with one that builds its app with a test profile that names no host. No environment variable, setting or argument of the shipped services changes a profile or a host. The policy has no exception for tests: on Linux the fake agent reports over its output or the run's socket.

### Must

**In the sandbox**

1. A command can't read the Groundly home, a linked folder, a file in the home, `/run`, the host's `/tmp` or another run's folder.
2. It can write only in its work folder, `/tmp` and `/dev/shm`, each up to its size, and nothing it wrote is on the host afterwards.
3. Listeners on the host's loopback, its own address, IPv4-mapped spellings and an abstract socket receive nothing. The same command unconfined reaches each of them.
4. Nothing on the host can connect to a port the run listens on.
5. Through the proxy, a stand-in for the allowed host receives the connection. Another name, another port, an IP address, a plain HTTP request, and an allowed name whose lookup gives a public address at launch and a private one later get `403`, and their stand-ins receive nothing.
6. A head that is too long or too slow and a 33rd connection are refused. While a run holds 32 silent connections and keeps opening more, `/health` answers and Stop works. After Stop the stand-in sees its connection close. A refused host's name is in no log.
7. A run reaches its socket, and can't replace or remove it.
8. Each refused system call fails, and each refused socket family fails through both `socket` and `socketpair`, on both processors, also through i386 and x32 on x86-64 and through 32-bit ARM where the machine can run it. The same probe in the same sandbox without the filter gets a different answer: where the kernel refuses anyway, the probe is chosen so that the error differs, and a family this kernel lacks is listed by the test and not counted as proven.
9. A crash adds nothing to the host's crash store. The same crash unconfined does.
10. A command holds no capability, can't create a user namespace (without that option it can), starts with descriptors 0, 1 and 2 only, and sees only its own processes and none of Core's or a service's environment variables.
11. A launch is refused when an opened path contains a closed folder, lies inside one, or reaches one through a link, and the closed folder's path is in the failed job's error. One that asks to write is refused.
12. After Stop returns, no process of the run is left, including one that detached, changed session and folder and closed its output. The run's folder is gone. After the service is killed no process is left either, though the folder may be.
13. A launch whose bubblewrap fails, or whose host refuses or never answers, gives the cause before the bridge stops waiting, and leaves no process and no folder.
14. The fake agent completes a run of each flow through the relay and the socket.

**Support**

15. Each row of the cause table gives its cause and command, over `GET /api/runs/agents` and in a refused run.
16. After the missing profile is loaded, a request more than 5 seconds after the last trial finds the sandbox without a restart (24.04 in CI).
17. With the service stopped, status names a cause the quick check finds and starts nothing. While it runs, status also names the trial's cause.

**Claude profile**

18. On Linux the launch opens exactly the paths listed above, nothing for writing, names one host and sets the three variables. The macOS launch is what it was.
19. nvm, fnm, Debian's and Fedora's layouts are accepted. A shim for `node`, a script, a Nix or Homebrew path and a Node below 22 are refused with the sentence.
20. A stand-in `claude` records what the check gives it: an empty config folder, the student's sign-in folder and no key from Core's environment. The folder is gone after every outcome.
21. Signed out (exit code 1), another kind of login, no answer and nonsense each end the run with their sentence, and nothing is launched. The answer's email address is in no log, trace or event.
22. Two runs at once check one after the other and never share a check. One run may use the check that a reading of the models or the limit has under way for the same sign-in, if it passes. A stop during the check ends the run, launches nothing, and the stand-in still finishes, also when the service stops during a check of 3 seconds.
23. A sign-in refused after a check gives the new sentence, and without one 8a's.

**Leftovers and the whole system**

24. With one cleanup made to fail, stopping the service still ends every other run.
25. After more launches on a linked folder that hangs than the default thread pool has threads, `/health` answers and a working run can be stopped. Each launch fails and names the folder.
26. The import contracts fail on a planted import of each kind, and pass without it.
27. An unreadable `sources.toml` fails the run at its start, naming the file, and nothing is launched.
28. The macOS sandbox tests pass unchanged.
29. The architecture spec, `.claude/rules/architecture.md`, the architecture map, the parity row and the README name Linux as supported, with the platforms above. The first two also say how Linux differs: a run has a network of its own, where it may listen but nothing outside can connect, and reaches only its profile's hosts through the proxy; the sign-in file is opened read-only; a unix socket in an opened folder is reachable; and the bridge starts `claude auth status` and `node --version` outside the sandbox. The 8a spec's criterion 31 and risks, and the comment in `_kill_inside`, name both limits of issue 78.

**Before the merge, by hand**

30. The sandbox tests pass in Debian 12 and Debian 13 containers, except 9, which needs a crash handler and is proven on the Ubuntu runners.
31. Paul, with the real Claude and a separately installed `claude`, in the Ubuntu 26.04 container: one whole run of each flow through Groundly on a small course, and one stopped.
32. Paul, the same with a login marked as expired. It counts only if the stored expiry time moved forward before the launch.
33. Paul, on the Mac: one run, since the bridge's code is shared.

### Later

| Item | Until then |
| --- | --- |
| A proxy the university or company requires | The launch fails and names the host and the proxy. One set in `/etc/claude-code` fails the run at its first request. With an expired login the run ends earlier, with a sign-in sentence. |
| WSL2 | Refused with its cause |
| A limit on a run's memory and number of processes | [Risk](#risks-accepted) |
| Shims of Volta, asdf and mise; Nix and Homebrew on Linux | The agent is unavailable, with the sentence above |
| A sign-in with a Console API key | The run fails, with the claude.ai sentence or with 8a's sign-in sentence |
| The trial's cause in status after the service has gone to sleep | Status says it is asleep. The run button still names the cause. |
| A login of its own for runs, which would survive a renewal | The run fails and asks to be started again |
| Tests on Fedora and Arch | Not claimed as supported |
| Ending a hidden process on macOS | Issue 78 |

## Risks accepted

- **A run fails when its login ends while it works**: because it expires, or because the student's own Claude or another run's check renews it. A login lasts about 8 hours and the check renews only in its last minutes, so a run started shortly before that can cross the moment. It is started again by hand.
- **A run can read the whole credentials file**, sign-ins of MCP servers included. What it reads can leave only through `api.anthropic.com`, but the proxy doesn't look inside a connection, so code that brings its own account there could send data to it. Course text alone can't cause this: the agent has no file or network tool.
- **A run needs a claude.ai sign-in on Linux.** A Console sign-in's API key is kept in Claude's own config file, which neither the check nor the run reads, so that student may be told to sign in.
- **The check runs the student's installed Claude, of any version.** Before 2.1.317 it could exit before a slow renewal was saved, which signs the student out. Before 2.1.41 it has no such command, and the run ends with "could not be checked". Stopping Groundly cuts short a renewal that takes more than 4 seconds.
- **`CLAUDE_SECURESTORAGE_CONFIG_DIR` isn't documented**, nor that an empty config folder makes the check renew. If a release changes either, runs fail with a sign-in sentence.
- **A login kept in a desktop keyring** would not be found. Claude's documentation says it is a file on Linux.
- **No memory limit.** Five runs take about 2.7 GB, plus up to 384 MB each for their files in memory. A hostile process could exhaust the computer's memory or processes.
- **A unix socket inside a folder the launch opens is reachable.** The opened folders are the adapter's package and Python's.
- **Debian is tested only on arm64 and only in containers**: neither its own kernels nor its x86-64 build.
- **Hostile code can survive a killed service on Debian.** Its kernel lets a process open another's memory through `/proc`, so such code can take over the sandbox's first process. It stays confined and has lost its proxy. Stop still ends it.
- **Hostile code can undo the core limit and crash.** Its memory, sign-in included, then lands in the student's own crash store.
- **bubblewrap and the kernel's namespaces are the boundary.** A flaw in them opens the sandbox. The filter removes the parts most often at fault.

## Left to the builder

- How the filter is written down for two processors, as long as every number has a test on both.
- How the service divides one sandbox's life between the two platforms.
- Where the sign-in check sits between the profile and the run.
- The exact wording of a cause, within the 200 characters the contract allows.
