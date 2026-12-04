# Backup and restore — design

Status: approved in conversation (Paul, 2026-12-05); a decision record follows through `/decision`.

## Why

A student wants to pick up exactly where they left off on another computer: every course, its topic map and question bank, **and their own test history**. Today the only way to move a course is a `.groundly` share bundle, one course at a time, and a share never carries `progress.db` by design. The student keeps the copy in a cloud drive (Google Drive is the motivating case), and wants it to stay current on its own: an hourly backup, plus a button to back up now and a button to restore.

Success: on a fresh machine, the student installs Groundly, opens the page, clicks **Restore from backup**, points it at the backup, and their courses, maps, questions and test history are all there. Search works without re-embedding.

## Goals

- One backup holds **all** courses: each course's `manifest.json`, `store.db`, `progress.db`, `materials/`, plus `config.toml`.
- A backup is a **folder** on this computer that the student chooses; a cloud drive's own desktop client syncs it. Restore accepts that folder or the zip a drive's website gives when the folder is downloaded.
- **Back up now** and an **hourly** switch on the page, and restore on the page; each also a CLI command or setting.
- Restore checks every course as thoroughly as `groundly import` does today, plus the incoming `progress.db`.

## Non-goals

- **No cloud API.** Groundly never talks to Drive, GitHub or any other service; it writes files into a folder. No OAuth, no token, no network call (decision 37's "no key" and "nothing leaves the machine except model downloads" hold: the student's own sync client moves the files, as their own Claude Code does for a page run).
- **No two-way sync or merge.** One machine at a time. Each backup replaces the previous one in the folder; if two machines back up to the same folder, the last one wins. Per-machine subfolders are a later option, not part of this.
- **No automatic restore.** Restore only runs when the student asks.
- **No change to Share.** A `.groundly` share bundle still never contains `progress.db`, `remote.db` or `activity.db`. UC-30's criteria stand unchanged.
- No GitHub target: course folders reach gigabytes (one here is 2.9 GB), GitHub refuses files over 100 MB, and git history would grow with every backup.

## Anti-goals (a failure even if it works)

- Share and backup blur together, so a student sends their test history to a classmate. Backup has its own verb, its own button and its own file layout; nothing in the Share dialog changes.
- A paired phone (Tailscale) can make the computer write to, or read from, a folder the phone names.
- A half-uploaded or hostile backup corrupts a course, or reaches the store unchecked.
- `remote.db` travels: it would let devices paired with the old machine into the new one.

## Constraints from the existing system

- Module layers (`.claude/rules/architecture.md`): nothing imports the client layer. The import pipeline lives in `groundly/cli/sharing.py::import_` today; the page cannot call it. Restore's per-course steps must move into a core module that both the CLI and the page call.
- The page loads no model. A course whose manifest's embedding pin differs from this install's needs re-embedding, which only the CLI may do.
- SQLite WAL + busy_timeout on every connection; a `store.db` may be open in `start`, a stdio `groundly mcp` and an index run while it is backed up.
- `progress.db` keys questions and topics by plain integer ids, never FKs (data-model.md), so it is only meaningful next to its own `store.db`. Both always travel together.
- Imported content is layer 3. An imported SQLite file is a trust boundary (grounding-and-privacy rules): shape checked before any table is read, because a hostile view runs when it is read.
- `-y/--yes` is the one way to skip a prompt.

## Approaches considered

1. **One zip holding a normal `.groundly` per course** (first proposal). Restore would reuse import per course unchanged. Rejected once hourly sync came in: a drive client uploads a changed file whole, so one multi-GB zip would upload in full every hour.
2. **A mirror folder (chosen).** The backup is a plain folder laid out like `~/.groundly`, restricted to an allowlist. Databases change and upload in MB; materials upload once. A drive's website still zips the folder on download, so a manual "download and restore" works.
3. **Docs only: "copy `~/.groundly`".** No validation, easy to copy `remote.db`, and a drive syncing live SQLite + WAL files produces corrupt copies and "conflicted copy" files. Rejected.

Page placement: three were mocked (a header button with a popover, a card under the courses, a section in the status popover). Paul chose **the header button**.

## The design

### Backup folder layout

```
<backup dir>/
  backup.json            # format version, groundly version, created_at, owner install id + machine name,
                         # and per course: sha256 of manifest.json, store.db, progress.db
  config.toml
  <course>/
    manifest.json
    store.db             # SQLite backup-API copy
    progress.db          # SQLite backup-API copy (fresh empty file if the course has none)
    materials/...        # copied when new or changed (size + mtime, or hash: builder's call)
```

Never written: `models/`, `remote.db`, `activity.db`, `start.json`, `.host-run/`, `.imports/`, WAL/SHM files.

`backup.json` marks a folder as Groundly's. Backup writes only into a folder that is **empty or already holds a `backup.json`**, and that is neither inside `~/.groundly` nor contains it. Anything else is refused with that reason, so a mistyped path never fills or prunes someone's Documents folder.

**Ownership** *(Claude's call, from the builder check)*. Each Groundly home gets a random install id on first need (a small file in `~/.groundly`, never backed up). `backup.json` records the id of the home that wrote it. Backup overwrites a folder only when its `backup.json` carries **this** home's id. Otherwise:
- the CLI asks ("this folder holds a backup from paul-mbp, 9 courses, made today 14:02 — replace it with this computer's 0 courses?"), and `-y` skips the question;
- the page's **Back up now** shows the same question as a confirmation;
- the hourly timer never replaces another home's backup: it records "blocked — this folder holds paul-mbp's backup" and the popover shows it.
**Restoring from a backup adopts its id**, so a machine that has just restored keeps backing up to the same folder without asking. This is what stops a fresh machine wiping a good backup before it restores.

### Writing a backup

- **Order per course:** materials first, then `store.db` and `progress.db`, then `manifest.json`; `backup.json` last for the whole run. A sync caught mid-run then holds databases whose materials are already there.
- **Each file is written to a temporary name in the same directory, then renamed** into place, so a sync client never uploads half a file.
- **Only what changed is rewritten.** A course whose `store.db` and `progress.db` are unchanged since the last backup is skipped (`PRAGMA data_version` within a process, or size + mtime of the db and its WAL across processes: builder's call, so long as a change is never missed).
- **Courses removed locally are removed from the backup**, and so are materials removed from a course, so a restore does not bring back what the student deleted. Only paths inside a folder holding `backup.json` are ever deleted.
- **One backup or restore at a time machine-wide:** a lock file in `~/.groundly` (non-blocking; a second runner skips with "a backup is already running" or "a restore is running"). The CLI, the page's **Back up now**, the hourly timer and restore all take it, so a backup never prunes a folder a restore is reading.
- `backup.json` is written last, with each course's file hashes. Until then the previous `backup.json` stays in place.
- A run records its outcome (finished at, courses written, or the failure with its cause) where the page can read it: a small state file in `~/.groundly`, never inside the backup folder. Builder chooses the file.

### Hourly backup

- Runs inside the process serving the page: `groundly start` and `groundly serve`, started in the app's lifespan and stopped with it. Enabled when `backup.auto` is true and `backup.dir` is set.
- If both processes run, the lock means only one backs up each time.
- No server running means no hourly backup; the CLI command still works, and a `launchd`/`cron` entry calling `groundly backup` is the documented alternative.
- A failure (folder gone, disk full, drive unmounted) is recorded and shown on the page. It never stops the server, and the next hour tries again.

### Settings

New `[backup]` section in `config.toml`: `dir` (absolute path, unset by default) and `auto` (bool, default false). Set through `groundly config set backup.dir …` / `backup.auto true`, and by the page through the same code.

### CLI

- `groundly backup [--to DIR]` backs up now, to `DIR` or to `backup.dir`, with per-course progress. No folder known → a specific error naming both ways to set one.
- `groundly restore PATH... [--replace] [-y]`. `PATH` is a backup folder, or one or more zips of one. Without `--replace`, a course that already exists is skipped and named. With `--replace`, each existing course asks for confirmation, unless `-y` is given. A pin mismatch offers re-embedding, as import does today.

### Restore

- **Reading the source.** A folder is read in place. A zip is extracted zip-slip-safe into a temporary folder under `~/.groundly/.imports/`, with entries limited to the backup allowlist. Drive splits large folder downloads into several zips (about 2 GB each), so restore accepts several zips and treats them as one folder. A zip whose single top-level directory wraps the backup (Drive's `Groundly/…`) is unwrapped.
- **A course must match `backup.json`** *(Claude's call)*: the sha256 of its `manifest.json`, `store.db` and `progress.db` must equal what `backup.json` records. Otherwise the course is refused with "this course's files do not match the backup — the drive may still be syncing, or a backup was running; try again once it finishes". This keeps a `store.db` from one run from being paired with a `progress.db` from another, whose plain integer ids would attach test history to the wrong questions. A folder or zip without `backup.json` is not a backup and is refused.
- **Every material must be present and intact** *(Claude's call)*: each `materials` row's file exists and its sha256 equals the row's. A missing or different file fails the course with "N course files missing or changed — the download may be incomplete (Drive splits large downloads: add every part) or still syncing". Hashing runs at disk speed, which is acceptable for a restore.
- **Per course, the import checks that exist today, in today's order**: manifest validated, `check_store_shape` first, then counts, tree and question checks. Then the **new `progress.db` check**: user_version not newer than known, exactly the expected tables and columns, no views or triggers, foreign keys clean, nothing read before the shape passes. A course without `progress.db` gets a fresh one.
- **Atomic per course:** each course is assembled in its own temporary folder under `.imports/` and renamed into place, replacing an existing course only when the student chose to. One course failing never stops the others; the summary names each skip and failure with its cause.
- **`config.toml`: only the course-processing settings travel** *(Claude's call)*. `[ingestion]` and `[retrieval]` are read field by field through the `Settings` model, so an unknown or invalid field is dropped and named, and written into this machine's config. `[web]` (Tailscale serving) and `[backup]` (a path that may not exist here, and hourly backups) always stay with this machine: a restore never turns on remote access or starts backups by itself. Existing values are replaced only when the student chose to (a tick in the dialog; `--replace` on the CLI).
- **The page cannot re-embed.** A course whose pin differs is skipped with "built with a different embedding model — run `groundly restore` in a terminal to re-embed it". Under today's pin this never happens.

### Page

- **Header backup button**, beside the status pill. Shown only on the loopback page; hidden for paired devices, like the phone button. Every backup and restore route answers `404` on the Tailscale socket, the way `/mcp` and `/api/remote*` do.
- **Popover:** last backup ("today 14:02", or the failure and its cause), the folder field, the hourly switch, a one-line statement of what a backup holds ("All 9 courses, your test history and settings. Paired devices and models are left out."), **Back up now**, **Restore…**. When no folder is set and a Google Drive folder exists (`~/Library/CloudStorage/GoogleDrive-*/My Drive`), the field suggests `<that>/Groundly`. A browser cannot hand the server a folder path, so the field is typed or pasted.
- **Restore dialog:** a path field (folder or zip; more parts when Drive split the download) → **Read** lists each course with *new* or *already here*, its size and test count. New courses are ticked; existing ones are unticked unless the student ticks them, and replacing asks for confirmation, stating that it deletes that course's questions and test history on this computer. **Restore N courses** runs with per-course progress, then a summary.
- **Empty courses page** on a machine with no courses leads with **Restore from backup**, opening the same dialog.
- Write routes follow the existing rules: the page's own `Origin`, a JSON body, strict Pydantic models, entries in the offline OpenAPI export. Long runs (backup now, restore) run in the server and report progress the page polls or streams: builder's call, matching the existing activity or runs patterns.

### Decision and docs changes (through `/decision`, same change set as the code)

- `progress.db` may leave the machine, but only in a backup, to a folder the student chose. Share and export never contain it; UC-30 stands.
- The page and the process serving it write files outside `~/.groundly` (the backup folder), and the page can create and replace courses through restore. `web/` still writes no rows to `store.db` itself: restore places whole checked files.
- New use case (UC-31, Back up and restore) in `docs/use-cases/sharing.md` with its acceptance criteria. At minimum: a backup restored on a fresh home gives identical courses and test history, and search works without re-embedding; a backup never contains `remote.db`, `activity.db`, `models/` or WAL files; a zip with an escaping entry, or a hostile `progress.db`, is refused and the rest restores; an existing course is never replaced without explicit confirmation; backup refuses a non-empty folder without `backup.json`; a home that has not restored from a backup never replaces it without confirmation, and the hourly timer never does; a course whose files do not match `backup.json`, or whose materials are missing or changed, is refused with that reason; a restore never changes `[web]` or `[backup]`; every backup and restore route is `404` on the Tailscale socket.
- Layout docs (`data-model.md`, spec §4/§7, `security.md`, `distribution.md`): the backup folder, `backup.json`, the lock and state files.

## Left to the builder

- Module names, and how the shared per-course import steps are split out of `cli/sharing.py`.
- Change detection for courses and materials, provided no change is ever missed.
- Where the last-backup outcome lives, and the restore progress transport.
- Exact API shapes and the header icon.
- How `restore` sees a course that a running `start` or MCP process has open while it is replaced. Today's import has the same exposure: match it, or close it if that is cheap.
