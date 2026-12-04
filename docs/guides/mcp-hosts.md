# Connecting MCP hosts (Claude Code, Codex, Antigravity) to Groundly

Groundly is an MCP server: `groundly mcp` speaks stdio and is spawned (and
killed) by the host — no daemon to manage. It works from any working
directory (subjects live under `~/.groundly/`).

**Prerequisites:** Groundly installed so `groundly` is on your `PATH`, and at
least one indexed subject (`groundly index <SUBJECT> <files...>` creates and
indexes it). No API key is needed for anything the host can call.

## Claude Code

```sh
claude mcp add --scope user groundly -- groundly mcp
```

`--scope user` makes Groundly available in every folder you open Claude Code
in. Without it, Claude Code registers the server for the current folder only,
and the tools are missing everywhere else. To connect one project only, drop
the flag, or check a `.mcp.json` into the project to share the setup:

```json
{
  "mcpServers": {
    "groundly": {
      "command": "groundly",
      "args": ["mcp"]
    }
  }
}
```

Verify with `/mcp` inside Claude Code — `groundly` should list ten tools (`list_subjects`, `search`, `get_page`, `outline`, `topic`, `submit_tree`, `submit_questions`, `remove_questions`, `progress`, `review_answers`).

### Map a course (topic tree)

Order matters: **connect first, then install the skills.**

1. Connect the server (above) and restart Claude Code if it was open.
2. Install the skills that tell your agent how to map a course, write questions and grade:

   ```sh
   groundly skill install
   ```

   It copies three skills (`groundly-map`, `groundly-questions`, `groundly-grade`) to `~/.agents/skills/` and to whichever of `~/.claude/skills/`, `~/.codex/skills/` and `~/.gemini/config/skills/` exist on your machine, removes the older single `~/.claude/skills/groundly/` skill after asking, and never edits a host's MCP config, which is why connecting stays a separate step. Re-running it is the upgrade path; it asks before replacing a different copy (`-y` skips the question), and a "no" skips only that skill. `groundly skill` shows whether each skill is installed or out of date across active agent directories, and `groundly skill uninstall` removes them.
3. In Claude Code, say *"map my course"* (naming the subject). The `groundly-map` skill reads `outline`, drafts a two-level tree and calls `submit_tree`. If a node is rejected as not matching the course, Claude rewords it in the course's own terms and submits again.
4. Run `groundly serve` (or `groundly start`, below) and open the printed URL (default `http://groundly.localhost:8765/`, or `http://127.0.0.1:8765/`; `--port N` to change it) to see the map. Each node shows its mastery; ask your agent to write questions on a topic, then take a test from the node's panel.

If the skills are installed but the server is not connected, it prints the connect command instead of failing. A subject indexed before the topic tree existed answers searches but fails tree calls with a "no such table" error: `groundly drop <SUBJECT>` and index it again once.

The check on each node shows that its topic appears in your course materials; it does not show that Claude's summary is correct.

### Tests (decision 44)

5. Say *"write me ten questions on OpenMP reductions"* (naming the subject). The `groundly-questions` skill picks the topic from `progress`, reads it with `topic` and its pages with `get_page`, writes questions citing their chunks, and calls `submit_questions`; rejected items are rewritten from their reason and resubmitted.
6. On the page, open the topic and press **Start test** (5, 10 or 20 questions), or **Test the whole course**. Choice questions are graded when you submit; written answers wait for review.
7. Say *"grade my test"*. The `groundly-grade` skill reads the written answers with `review_answers`, judges each against its reference answer and cited slides, and records a verdict and a comment that the result page then shows. A verdict is final.

The question check shows a question is well formed and about its cited slides, not that its answer key is right. A wrong question can be removed by the number its result shows: ask Claude to remove it.

### Buttons instead of phrases (decisions 46, 55, 57)

When `claude` or `codex` is on your PATH (macOS or Linux), the page does steps 3, 5 and 7 for you: **Create topic map** maps a subject that has no map yet, **Write questions** in a subtopic's panel brings it to 10 questions, **Write questions for its subtopics** on a big topic brings each of its subtopics below 10 up to 10, and **Grade now** on a result reviews every written answer awaiting review. The page starts your own Claude Code or Codex in the background with Groundly's tools only, shows its steps with a **Stop** button, then its summary, and reloads the map or result. Re-mapping and explaining stay in the chat.

- **Each click uses your own plan** (Claude, or ChatGPT/Codex), like asking in the chat. Groundly holds no key and reads no Codex credentials. One run works at a time and further clicks wait their turn (up to 10), so you can queue several courses; Stop keeps what was already stored.
- **The model** for Claude Code is its built-in default; your `model` setting is not read. For a cheaper model, pick one in the page's switcher or start Groundly with `ANTHROPIC_MODEL` set, e.g. `ANTHROPIC_MODEL=sonnet groundly start`. For Codex the switcher lists the models and efforts Codex itself reports.
- **Claude Code runs load none of your settings** (no hooks, plugins, CLAUDE.md or other servers). **A Codex run loads your own `CODEX_HOME`**: your Codex config and your global `AGENTS.md` apply, like a chat session.
- **Finding the agents:** Groundly reads the PATH of your interactive login shell as well as its own, so an agent installed from your shell is found even when `start` was launched by an app. Only PATH is read from it: a `CODEX_HOME` set in a shell rc file isn't seen when `start` was launched by an app.
- **No buttons** without `claude` or `codex` on a PATH Groundly can see, or on Windows: the page shows the phrases to say instead.
- A run that fails names why: not logged in, Groundly's server not connecting, the isolation check, or the 20-minute limit.

#### Codex runs (decision 57)

A Codex run uses `codex app-server` (Codex 0.172.0 or newer) on your own `CODEX_HOME`. Eighteen Codex features are switched off for the run: the shell, browser, computer use, image generation, plugins, apps, hooks, subagents and Codex's own approval reviewer, among others. If Codex doesn't list its models, it isn't offered until a later refresh finds them. File changes are not a feature to switch off: they ask first, Groundly refuses, and the sandbox is read-only. The thread is ephemeral and the approval policy `untrusted`, with Groundly as the only approval reviewer; your `notify` program doesn't run, and if Codex doesn't apply these settings the run ends before it starts; web search is disabled and every MCP server you configured is disabled for the run. Groundly joins as a separate server named `groundly_page`, exposing only the flow's tools. Groundly answers every approval request: anything outside the flow's tools, or any other item that runs, ends the run `isolation_failed`. The boundary is enforced while the run is in progress, not proved before it starts. Antigravity (`agy`) is not offered.

## Codex

```sh
codex mcp add groundly -- groundly mcp
```

Or add to `~/.codex/config.toml`:

```toml
[mcp_servers.groundly]
command = "groundly"
args = ["mcp"]
```

Then run `groundly skill install` (it installs the three skills to `~/.codex/skills/` and `~/.agents/skills/`). Mapping, writing questions and grading in chat all work here; the page's buttons run Codex too (see Buttons, above; decision 57).

## Antigravity

Add Groundly to `~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "groundly": {
      "command": "groundly",
      "args": ["mcp"]
    }
  }
}
```

Then run `groundly skill install` (it installs the three skills to `~/.gemini/config/skills/` and `~/.agents/skills/`). Mapping, writing questions and grading in chat all work here; the page's buttons run Claude Code or Codex; Antigravity is not offered.

## Several sessions: `groundly start`

Each stdio connection spawns its own Groundly. While `groundly start` runs, each of those sends the tools that need the models (`search`, `submit_tree`, `submit_questions`) to it, so the models load once however many sessions and hosts are open; without `start`, each loads them on its first search (decision 54). When several sessions use Groundly at once (say, one per subject), run it:

```sh
groundly start                   # page at http://groundly.localhost:8765/, MCP at http://127.0.0.1:8765/mcp
```

It binds 127.0.0.1 only, opens the page, and prints the connect command, the same stdio one as above:

```sh
claude mcp add --scope user groundly -- groundly mcp
```

Hosts registered over stdio need no change, and keep working when `start` is stopped. A host that can only connect by URL gets that command from `groundly start --http`:

```sh
claude mcp add --scope user --transport http groundly http://127.0.0.1:8765/mcp
```

Such a host must keep `start` running while you work: its tools fail while it is stopped. Register one way or the other, not both: two entries named `groundly` make the host pick one. If the page's `groundly.localhost` address does not open, use the printed `127.0.0.1` one. The MCP URL uses the IP on purpose: Claude Code looks names up through the operating system, which on some Linux setups asks outside DNS about `*.localhost`.

## HTTP transport (`groundly mcp --http`)

For hosts that connect to a URL instead of spawning a stdio subprocess, run
the same server over Streamable HTTP:

```sh
groundly mcp --http              # binds http://127.0.0.1:8000/mcp
groundly mcp --http --port 9000
```

It binds 127.0.0.1 only. Point the host at the URL:

```sh
claude mcp add --scope user --transport http groundly http://127.0.0.1:8000/mcp
```

or in `.mcp.json`:

```json
{
  "mcpServers": {
    "groundly": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

Unlike stdio, you manage the process yourself — the host does not start or
stop it.

## What the host gets

| Tool | What it does |
|---|---|
| `list_subjects` | subjects with title and material/page/chunk counts |
| `search` | top-k ranked chunks with citations; the host composes the answer |
| `get_page` | takes a citation `uri` from `search` and returns the verbatim chunks on that page |
| `outline` | a subject's materials with their page headings, and its current topic tree with ids |
| `submit_tree` | stores a topic tree the host wrote; Groundly picks each node's sources and rejects the whole tree if any node is not in the course |

Citations carry URIs like `groundly://<subject>/<file>#page=N`; the same
document is readable as an MCP resource (`groundly://<subject>/<file>`,
chunks grouped by page). Everything stays local: the only network traffic is
model downloads (Hugging Face, and RapidOCR models for a non-default `--ocr-lang`).

Try it:

> Using groundly, what subjects do I have indexed?
>
> Using groundly, search my OS subject for what causes a deadlock, then open the page it cites.

If the host reports the server as failed to start, run `groundly mcp` in a
terminal yourself — import/config errors print there. (It waiting silently on
stdin means it's healthy; Ctrl-C out.)
