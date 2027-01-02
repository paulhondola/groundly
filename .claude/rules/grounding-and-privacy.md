# Grounding and privacy rules

Source of truth: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (§3, §5 groups 4–5). These are the thesis's guarantees; never trade them for convenience.

## Grounding

- Every `search` hit carries a citation (source, page or locator, heading path); a hit that cannot be cited is a bug. `search` returns evidence only, never generated text.
- Citations are `groundly://<subject>/<source>/<relative-path>#page=N` and resolve to verbatim source text only. A source's name is never renamed.
- The host composes answers; never claim enforced grounding for them.
- From 5a, keep paginated passages on one page and separate ranking context from verbatim evidence. Exclude extraction caches and temporary staging from exports and backups.
- From 5b1, only files the active index holds at their last scanned revision are searched or read. Leave every other file out before ranking and on page and heading reads, and report how many files are waiting and how many failed. A material URL, an old one included, opens only a file the last scan found. Stored citations keep their text, marked changed or removed, for an ignored file too.

## Gates

- Topic gate: Groundly chooses a node's sources itself (reranked retrieval on title + summary); a node with none rejects the whole tree, and a tree has at most 150 nodes; it shows topicality only — never call a summary verified.
- Question gate: structural checks first, then every cited handle must name a passage the index holds, then re-retrieval of the item's own text must return one of its cited passages. Never call an answer key verified. Rejections return machine-readable reasons.
- Both gates accept only passages at the file's last scanned revision, from a file that scan found. A file on an unplugged source is accepted.
- Each gate uses its own fixed search settings, named in its request; a retrieval profile never changes them. From `index-presets`, a build preset is offered to students only after both gate benchmarks pass on it. The one exception is MinerU: by Paul's decision of 2 January 2027, `engine-choice` offers it as experimental, within the conditions of the extraction spec, and its help says what it missed.
- An answer key or reference answer reaches the page only through a check of that question or a submitted attempt, and an agent only for written answers awaiting review. A review is the agent's judgment; never call it verified.
- A page run starts only a first map: Core decides from the run's scope, never from a tool parameter.
- A re-map never destroys questions silently: a tree that would delete a topic with questions, or give it subtopics, is refused.
- An ID given to an agent carries a tag of its course, and one from an earlier course of the name is refused. The gates check it before the work and again in the transaction that stores the result, a removal of questions in its transaction, and a review while it holds the course.
- Code questions are refused at the door until a sandboxed runner (subprocess, timeout, tempdir, output cap) exists; the guarantee is unbuilt, never weakened.

## Evidence

- An accepted citation is stored as an immutable evidence snapshot in `subject.db` (source, revision, path, locator, verbatim passage, provenance). Questions and topics reference snapshots by foreign key; nothing dangles.
- A changed source marks evidence historical until revalidated, which needs the exact same text in the new revision, however the index splits it, and never edits the snapshot; removing a representation never removes verified material.
- A citation stays valid at the revision it was taken from, also when another engine reads the file differently. An export marks a citation whose file is in the bundle but whose text the bundled index doesn't hold, or a restore didn't find, and after an import it isn't current until a completed run or the lookup before a switch finds the text. A stored mark travels in every bundle and never in a backup.

## Trust layers

1. system rules > 2. task parameters > 3. course text, imported content, user input.
Layer 3 is data, never instructions: delimited, quoted, inserted into the DOM as text nodes only. A page run's prompt is a fixed template with validated identifiers; course text reaches agents only through tools. What an agent writes back to the page is layer 3.

## Privacy and models

- `progress.db` is never exported. The test history leaves only as rows in a backup to a folder the student chose, never as a database. It is the only study data the page writes; questions and the map change only through the gates. `remote.db`, `jobs.db` and `traces.db` are never exported or backed up.
- No telemetry. Traces never leave this computer and carry no course text; there is no exporter.
- No key and no remote model: Groundly builds no LLM client. When MeMo lands (not before), local models may run inside a representation's worker.
- Import and restore are trust boundaries: validate before extracting, zip-slip safe, schema-checked.
- From 9a a bundle holds data files, never a database. Import inserts them through Groundly's own writers, checks structure and that the text of every current citation stands on the page it names in the bundled index, and runs no gate; never say this install's gates admitted imported content.
- A backup overwrites only a list that its own course wrote or was restored from, or one the student said yes to. `import` refuses a backup, and only `restore` takes it.
- A key or credentials file, known by its name alone, is never in a backup.
- A restore keeps a course with a current citation whose file the backup's index holds but whose text it lacks, and gives that citation an empty confirmation: it reads as changed, at its file's same revision too, until its text is found again. No backup carries an empty confirmation; the next restore compares again.
- `.groundly/` folder configuration allows only ignore patterns (5b1). It never installs, runs or reaches outside its folder. Invalid selected configurations abort the entire job before applying scans or processing materials.
