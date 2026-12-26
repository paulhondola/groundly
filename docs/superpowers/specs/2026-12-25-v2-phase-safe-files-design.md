# Groundly v2 `safe-files` — Nothing lost when a drive goes or Groundly stops

**Design approved · 26 December 2026** · Issues [77](https://github.com/paulhondola/groundly/issues/77), [139](https://github.com/paulhondola/groundly/issues/139) and [137](https://github.com/paulhondola/groundly/issues/137) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 9a](2026-12-21-v2-phase-9a-bundles-design.md) · [Phase 5b1](2026-12-22-v2-phase-5b1-current-files-design.md)

## Intent and scope

A student studies from a USB stick, pulls it out at the wrong moment, exports a course into a folder others write to, and stops Groundly in the middle of work. None of that may lose a file, or report a success that didn't happen.

| In this phase | Not in this phase |
| --- | --- |
| When a course folder's drive goes during a run, nothing is marked as deleted | A linked folder that is already empty when a run starts: 5b1's behaviour stays |
| A file that can't be looked at keeps what Groundly knows of it | Earlier copies not scanned when a later folder of a merged job fails: `bundle-fixes` |
| `--copy` never puts an empty or partial copy in place because a drive went, apart from the first of the [risks accepted](#risks-accepted) | Removing one source from a course |
| Export leaves a file alone that appeared while it worked | Faster exports, and progress: `bundle-fixes` |
| `groundly stop` returns when Groundly has ended | Stopping agent runs better: `sandbox-leftovers` |
| A stop during `groundly remove` leaves nothing half removed | |

## What was checked first

Throwaway prototypes and scripts, not in the repository. macOS on an M1 Pro, with disk images pulled out by force. Linux in virtual machines on the same Mac, with kernels 6.1, 6.12, 6.18 and 7.0 and an emulated USB stick that was really unplugged. Nothing ran on Windows, on a real USB stick or on a real network share.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Does export overwrite a file that appears meanwhile? | Yes, without a question, and it reports success. | Take the name before moving the bundle there. |
| Can a name be taken on every file system? | Creating the file exclusively works on APFS, exFAT and FAT32, and refuses a file, a folder and a broken link. A hard link and an exclusive rename both fail on exFAT and FAT32. | Exclusive creation. |
| What does a pulled drive look like on macOS? | The folder is gone, or an empty one on another device is left. | Compare the device. |
| And on Linux? | A FAT stick stays mounted, lists nothing or part of its names **without an error**, and keeps its device and root number. Its device's entry in `/sys/dev/block` is gone. | Also ask whether the device still exists. |
| Is a folder's inode number a safe identity? | No. FAT, exFAT and sshfs on Linux give a healthy folder a new number when memory is short. Healthy folders were reported unavailable. | Compare the device only, never the inode number. |
| Does Python's version matter? | Yes. A file whose attributes can't be read is silently recorded as deleted on 3.14, and its passages are removed. On 3.11 to 3.13 the whole job fails. | Look at each file once, with the error in hand. |
| When does `groundly stop` return? | Always before Core has ended. Core went on for up to 31 s with a 1.5 GB export, and for up to 82 s while it hashed a 60 GB file. A `start` in that gap ran a second Core, which deleted the first one's unfinished export. | Core ends at once, and `stop` waits for it. |
| Is it safe to cut the work off? | Yes, but for one case. After 52 cuts at different moments of copies and imports, and stops during scans, exports and index jobs, every database, copy and course was whole and the next start worked. `groundly remove` was the exception. | End hard, and make removal survive it. |

With the prototype, `stop` took under 1 s when idle, up to 3.5 s while scanning, copying or indexing, about 6 s during an export or a removal (7.8 s at most), and 21 s with every service frozen and a request held open. In 376 forced pulls on the Mac, 94 each on APFS and exFAT with Python 3.11 and 3.14, only the drives inside a course that [Risks accepted](#risks-accepted) names lost a record. A scan of 20,000 unchanged files took as long as on `main`.

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Work in progress at a stop | Cut it, as a crash does. The next start already has to undo or finish what a crash leaves. | Let it end: `stop` would take as long as the longest copy. Checks for a stop in every loop: more code in each, and one that is forgotten brings the bug back. |
| How `stop` knows that Core has ended | Core's port. Core holds it until its process is gone, however it ends. | `start.json`: deleted before the end, and left behind by a killed Core. The process ID: a dead process that nobody collects still counts as alive. |
| A file that appears during an export | Refuse, and leave it alone. | Ask again: a script waits forever, and a closed terminal leaves a hidden file. |
| How a pulled drive is noticed | Same device as when the run began, asked again after the files are read. | Hold the folder open: it hides the pull on Linux and keeps the student from ejecting the drive. List twice: twice the time, and both can be wrong. |
| A first `--copy` of an empty folder | Refuse it at the request, before anything is written. The job checks again. | Only in the job: the course then lists a source that never existed. |

## When a drive goes

**The check.** Before a run reads the ignore rules, it notes the device of every folder it will read. It asks again once that folder's files are listed and hashed. The folder **stayed** when it can still be listed and entered, is on the same device, and that device still exists. The last question is asked last, because Linux can answer a listing a few milliseconds before it notices the pull. It exists only where `/sys/dev/block` does, and is skipped where the device number names no device, as for network folders and Btrfs drives. The inode number is never compared.

**Folders inside a course** get the same check. The scan notes the device of each folder when it first sees it, which is when it has listed the folder above, and compares after listing the folder itself. One that changed counts as a folder that can't be listed.

**Files.** The scan asks for each file's details once. If that fails:

- The file is gone and its folder stayed: it was deleted.
- Anything else: Groundly can't say. The file keeps its record, its passages and its evidence, and the job reports it as failed with the cause.

A file with a new size or time is read as well. If that fails and its folder didn't stay, it keeps its record too. If its folder stayed, it fails as today.

| What happened | Linked folder | `--copy` |
| --- | --- | --- |
| The course folder's drive goes at any moment from the reading of its rules to the end of its hashing, also while another folder is scanned | Unavailable for this run. Nothing about it is recorded. | The job fails and the earlier copy stays. |
| The same, while files are copied | | The job fails and the earlier copy stays. |
| It goes and is back within the run | Unavailable, or everything unchanged, or some files reported as failed. Every record is kept, apart from the risk accepted below. | The job fails, or the copy is complete, apart from the same risk. |
| A drive mounted inside the course folder goes after the scan first saw its folder, and stays out | Its files keep their records and are reported | The job fails and the earlier copy stays. |
| That inner drive was out before the scan first saw its folder, also when it went while another folder of the course was walked | Its files count as deleted, as today | The copy loses them until the next `--copy`, as today. |
| The course folder is there but empty when the run starts | As in [5b1](2026-12-22-v2-phase-5b1-current-files-design.md#scanning-and-indexing): files leave search, passages stay, and they come back without being indexed again | Refused |
| One file or folder can't be looked at | It keeps its records and is reported | The job fails and the earlier copy stays, as today. |

- A copy that had read every file before the drive went is complete, so it succeeds.
- A copy that has just been put in place is compared with itself from then on, not with the folder it came from.
- **Folders that can't be looked at at all**, such as one below a locked folder, are treated alike on every Python version: unavailable in the course list and in a job, and refused by name when linked. Today Python 3.11 to 3.13 fails the job or marks the course as broken.
- The cost of a scan stays what it is: two looks at each file instead of four, and two at each folder.

## Copying a folder

- `groundly index <subject> <folder> --copy` is refused at the request when the folder holds no file that a scan could read. Nothing is written: no course, no source, no job. This also holds when the copy exists. The check stops at the first file it finds, and leaves a folder it can't look into to the job, which names the cause.
- Ignore rules don't count here. A folder whose rules leave out every file is accepted and its copy holds only the rules, also the first time.
- The job checks again, because the drive can go in between.
- A failed first copy says "nothing was copied". Today it says "the copy is unchanged".

## Export

- The bundle is written under a temporary name beside the target, as today. Then the target's name is taken by creating it exclusively, and the bundle is moved over it. On Windows a rename refuses an existing name by itself, so the bundle is simply renamed.
- If the name is taken, the export fails, and whatever is there stays. The temporary file is deleted.
- A yes to "Replace?" or `-y` covers the name, not the file that was there: a newer one is replaced too. A broken link counts as something that is there, so it is asked about.
- Export deletes only its own temporary file. If the last move fails after the name was taken, an empty file stays at the target.
- `--to backups/` and `--to backups/.` name a folder. Without that folder the export is refused, instead of writing a file named `backups`.

## Stopping

**Core.** On a stop, Core finishes its requests for up to 5 s and records its jobs as interrupted, as today. Then it ends its services, writes its last traces, deletes `start.json` if it is its own, and ends the process at once. A thread that still hashes, copies or packs is cut off. The same holds when Core ends through an error, except that a job may then read failed instead of interrupted. A start that fails before Core serves ends as today.

**The port.** Core keeps its port until its process is gone, and listens on it from the moment it has it. So a second Core can never run beside one that is still ending, and of two that start together one is refused.

**`groundly stop`** sends the signal and waits until the port is free, for up to 30 s. The longest orderly end is about 21 s. On Windows, where the signal ends Core outright, it waits until Core no longer answers, as today. It never deletes the `start.json` of a Core that started later. A killed Core's file stays and is ignored, as today. If the time runs out, it fails, names the process and leaves `start.json`.

**What a cut leaves.** This replaces 9a's promise that placing runs to its end.

| Cut during | After the next start |
| --- | --- |
| A first `groundly index` of a new course, before the course is registered | No course and no folder of it. The same command makes the course. |
| A scan | As before the run, or the whole scan is recorded. The job reads interrupted. |
| A copy | The old copy or the new one, whole. The job reads interrupted. |
| An import, with or without `--replace` | The old course or the new one, whole. The job reads interrupted. |
| An export | Nothing in the target folder and nothing in `transfers/`. The CLI says that Groundly isn't running or, once the bundle is being sent, that the export was cut off. |
| `groundly remove` | The course is gone, and its files are deleted. A cut before its folder is moved leaves the course as it was, except that its index may be gone, and so may a copy that an earlier failed `--copy` or import had set aside. The next `groundly index` builds it again, or a second `groundly remove` ends the removal. |

**The rule for all later work:** a stop can cut Core off at any point, as a crash can. Whatever Core writes must survive that, and the next start, or the same command again, finishes or undoes it.

**Removing a course.** `groundly remove` first moves the course's folder into `transfers/`, in one rename, and deletes it there. Today a stop during a long deletion leaves a folder that is in no list and blocks its name. A deletion that fails is reported as today, but the course is already gone and the next start deletes the rest. When `subjects/` is on another disk than the rest of the home, the course is deleted in place instead, and a stop during that can leave it half removed, as before. Linked folders are never touched.

## What the student reads

| When | Message |
| --- | --- |
| A file appeared during an export | `<target> appeared while the bundle was written, and was left alone — export again, or choose another place with --to` |
| `--to` names a folder that isn't there | `no folder at backups — check the path` |
| `--copy` of a folder without a file | `<folder> holds no file to index — nothing was copied`. In a job with an earlier copy: `— the copy is unchanged` |
| The drive went during a copy | `cannot reach <folder> — is its drive plugged in? nothing was copied`, or `the copy is unchanged`. For a drive inside the course that goes while its files are copied, as today: `could not copy <folder>: <error>`, with the same ending |
| A file can't be looked at | `cannot look at the file: <cause>` |
| A folder can't be listed | `cannot list folder — check its permissions, or whether its drive is plugged in` |
| Core didn't end in time | `Groundly did not stop within 30 s — process <N> is still ending. Wait before you start it again.` |
| `start` while the old Core is ending | `port 8765 is in use — another program holds it, or Groundly is still stopping` |

## Acceptance

### Must

The first of the [risks accepted](#risks-accepted), in both its cases, is an exception to 1, 4 and 8.

**Drives and files**

1. A course folder that disappears, or is replaced by an empty one on another device, is unavailable for the run, and its rows, passages and evidence are as before. Tested at each moment: while an earlier folder is scanned, while its files are listed, looked at and hashed. The next run with the folder back reports every file unchanged and sends none to RAG, apart from files edited before the drive went.
2. A folder whose inode number changes during a run, with the same device, is scanned as usual.
3. On Linux, a folder whose device no longer exists is unavailable, though it can still be listed and looks unchanged. A network folder is never asked for its device. Tested with a stand-in for `/sys/dev/block`, because no test can pull a stick.
4. A file whose attributes can't be read keeps its row, passages and evidence, is reported with the cause, and is unchanged in the next run that can read it. The same holds for one that is gone together with its folder. A file that is gone from a folder that stayed is missing, as today.
5. A drive mounted inside a course folder that goes after the scan first saw its folder and stays out, right after its folder was listed or while an earlier folder beside it is walked, loses no record, and `--copy` fails with the earlier copy byte for byte as it was.
6. A course folder below a locked folder is unavailable, on Python 3.11 and 3.14 alike: its course is listed, the run's other folders are indexed, and linking it or exporting into it is refused with a message.

**Copies**

7. `--copy` of a folder with no file, only hidden files or only links is refused, and `subjects/` and the job list are as before. With ignore rules that leave out every file it succeeds, the first time too.
8. A drive that goes while a copy lists, looks at or copies files fails the job with one of the messages above. A first copy leaves no copy and nothing in `transfers/`. A later one leaves the earlier copy byte for byte as it was.
9. A folder emptied between the request and the job fails the job in the same way.

**Export**

10. A file, a folder and a broken link that appear at the target while the bundle is written are each left as they are. The export fails with the message, exit code 1, and no temporary file stays.
11. After a yes, and with `-y`, a file that appeared meanwhile is replaced. A broken link at the target is asked about.
12. `--to backups/` and `--to backups/.` without that folder are refused and write nothing.
13. When the final move fails, no file but the export's own temporary one is deleted.

**Stop**

14. When `groundly stop` succeeds, Core's process and its services have ended, and nothing in the Groundly home changes afterwards. Checked with a real Core while idle, while it hashes a large file, copies a folder and writes an export. After each cut the next start works, `transfers/` holds no leftover file, copies and courses are whole and cut jobs read interrupted.
15. A `groundly start` during a stop never gives two Cores: it is refused, or its Core starts after the first has ended. Of two starts at the same moment one is refused.
16. A Core that doesn't end within 30 s makes `stop` fail with the message and exit code 1, and `start.json` stays.
17. A Core killed while `stop` waits counts as stopped, also when nobody collects the dead process. The `start.json` of a Core that started later is never deleted.
18. A Core that ends through an error after it announced itself leaves no `start.json`, no service and no waiting thread, and exits with an error code.
19. A stop while `groundly remove` deletes files leaves the course out of every list, its name free to use again, and nothing of it after the next start. A stop between dropping the index and moving the folder leaves a course that the next `groundly index` makes searchable again and that a second `groundly remove` removes. Its linked folders are byte for byte unchanged in both cases.

**With real drives and a real Core**

20. On a Mac, with disk images on APFS and exFAT that are pulled out by force: criteria 1, 5 and 8, and ten runs over a healthy folder on a drive that are never unavailable.
21. Scanning an unchanged folder of 20,000 files takes no more than 10% longer than on `main`, by the median of five runs each.
22. The tests for drives and for export also run in the Windows CI job.

### Later

| Later | Until then |
| --- | --- |
| After a stop that ran out of time, `stop` and `status` say that Groundly is still ending | They say it isn't running. `start` is refused and says that Groundly may still be stopping. |
| A first `--copy` that fails in the job, such as for an unplugged drive, leaves no source behind | The course lists it as unavailable, as today. Running the same command again makes the copy. |
| A course's line in `groundly subjects` counts files that couldn't be looked at | Only the job reports them. |
| A `groundly remove`, or an export that is still collecting its data, says so when a stop cuts it off | It prints `Groundly answered HTTP 500`, as today. The table above holds. |
| Export says why when such a file can't be put in the bundle | It says to index the course again, which helps once the file can be read. |
| On Linux, a pulled stick with an encrypted volume or Btrfs is noticed | Its files can read as failed, or as missing if the system has forgotten them, until a run with the stick back. |

### Paul

None. An agent can run every check, and approving this spec covers the messages.

## Risks accepted

- **A drive inside a course folder that is out before the scan first sees its folder** looks exactly like deleted files. No check can tell them apart. The same goes for a drive, the course's own included, that is back before the next look at its folder: its files can then read as missing or failed, and a copy can lack them or hold only the ignore rules. The next run or the next `--copy` with the drive in repairs that. The original folder is never touched.
- **A course folder that stays empty** after its drive went is protected for the run in which it went. The next run reads it as an emptied folder, as 5b1 decided. Its passages stay.
- **A pull within milliseconds of the last check** on Linux can still be missed. It was in 0 of 120 tries.
- **A network folder that hangs** holds up its run for as long as the system waits, as today. If such folders or 14 exports at once take all of Core's threads, a stop runs out of time.
- **Windows** wasn't tried. Its services may write for a moment after `stop` returns, as today. Only the tests for drives and export run there, in CI.
- **A program that connects while Core is ending** waits until it has ended, 30 s at most, and is then cut off. Today it is refused at once.
- **An export cut in the instant between taking the name and moving the bundle** leaves an empty file at the target.
- **No real USB stick was pulled.** Disk images and an emulated stick stand in for it.

## Changes to other documents

With this spec:

- **Architecture spec:** group 1 gains when `stop` returns, group 3 that a stop cuts work as a crash does.
- **`.claude/rules/architecture.md`:** the rule for all later work, for approval with this spec.
- **9a:** the export's target, placing during a stop, and a first copy of an empty folder. **5b1:** what an unplugged drive loses, and the empty original. **Phase 2:** when `stop` returns, and how a course is removed. Each says "From `safe-files`".
- **Feature cards:** `bundle-fixes` no longer carries the export's overwrite, the wording of a failed first copy, `--to` with a folder that isn't there, or "Export stops when Core stops".

With the code: the merged row in section 7 of the architecture spec, the architecture map's phase table, and the parity rows of `groundly index`, `groundly start` and `groundly export`.

When it lands, issues 77, 137 and 139 and card [`bundle-fixes`](https://github.com/paulhondola/groundly/issues/119) lose what this phase built.

## Left to the builder

Names of functions and fields, where the check for an empty folder lives, how the tests stand in for a pulled drive, and wording that isn't in the table above.
