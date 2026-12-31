# Issue tracker: GitHub

Issues and PRDs for this repo live as GitHub issues. Use the `gh` CLI for all operations.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies.
- **Read an issue**: `gh issue view <number> --comments`, filtering comments by `jq` and also fetching labels.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: `gh issue close <number> --comment "..."`

Infer the repo from `git remote -v` — `gh` does this automatically when run inside a clone.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view <number> --comments` and `gh pr diff <number>` for the diff.
- **List external PRs for triage**: `gh pr list --state open --json number,title,body,labels,author,authorAssociation,comments` then keep only `authorAssociation` of `CONTRIBUTOR`, `FIRST_TIME_CONTRIBUTOR`, or `NONE` (drop `OWNER`/`MEMBER`/`COLLABORATOR`).
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either — resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Run `gh issue view <number> --comments`.

## The board

Unbuilt v2 work is on the [board](https://github.com/users/paulhondola/projects/6). The repository is public, so leave security and privacy holes, private paths, course text and student data out of every issue, commit, spec and PR.

- **Component:** an issue labelled `component`. Its key is its title in lower case with hyphens, such as `backup-and-sharing`. Its **Spec:** line links its spec once that is on `main`.
- **Card:** an issue titled `<key>: ...` under a component, with the label `page` if it changes the page and `database` if it raises the version of an existing database. Its key is its ID everywhere: `/servo-phase <key>`, the worktree, the branch after its kind (`feat/<key>`) and `**Lands after:**`.
- **Not a card:** an issue whose body starts with `**Parked`, and one titled `<key>: later` or `Later: ...`. Don't go by the label `later`, because the card `sandbox-leftovers` has it.

| Status | Meaning | Set by |
| --- | --- | --- |
| Backlog | It can't start yet | The board, when the issue is added |
| Ready | It can start, as below | The session that merged the spec or the last blocker |
| In progress | An agent plans or builds it | `/servo-phase`, or whoever starts the delivery of an approved card |
| In review | Its PR is ready or held for Paul | Servo, during the delivery |
| Done | Its PR is merged | The board, when the issue closes |

### Set a status

```sh
gh project item-edit 6 --owner paulhondola --url <issue URL> --field Status --value "In progress"
gh issue view <number> --json projectItems --jq '.projectItems[0].status.name'
```

The second command reads it back. If the first fails, say so and go on: the board never stops a delivery. When Paul gives up a card or its PR, set it back to `Ready` or `Backlog`, because a `page` or `database` card left at work blocks the others.

### What can start

A card can start, and is Ready, when all of these hold:

- It has no open blocker.
- It isn't parked.
- Its component's spec is on `main` and has items with this card's key, or it is its component's only card, whose spec `/servo-phase` writes. An only card never had another card beside it, closed ones included. A parked issue isn't a card, so it doesn't count here.

List the components with their keys, one component's issues with the parked ones marked, and the Ready cards by priority:

```sh
gh issue list --label component --state open --json number,title --jq '.[] | "\(.number) \(.title | ascii_downcase | gsub(" ";"-"))"'
gh api 'repos/{owner}/{repo}/issues/<component>/sub_issues' --jq '.[] | {number, state, title, parked: ((.body // "") | startswith("**Parked"))}'
gh project item-list 6 --owner paulhondola --query 'status:Ready' --limit 100 --format json --jq '[.items[] | "\(.priority) \(.title)" + (if ((.labels // []) | index("page")) then " (page)" else "" end)] | sort | .[]'
```

Look up a card, what it blocks, and the `page` cards at work. For `database` cards, change the label in the last command:

```sh
gh issue list --state all --limit 500 --json number,state,title,body,labels,parent,blockedBy,projectItems --jq '.[] | select(.title | startswith("<key>: ") and (endswith(": later") | not)) | {number, state, parked: (.body | startswith("**Parked")), parent: .parent.number, page: any(.labels[]; .name=="page"), blockedBy: [.blockedBy.nodes[] | select(.state=="OPEN") | .number], status: .projectItems[0].status.name}'
gh issue view <number> --json blocking --jq '.blocking.nodes[] | "\(.number) \(.title)"'
gh issue list --label page --state open --json number,title,projectItems --jq '.[] | select(.projectItems[0].status.name == "In progress" or .projectItems[0].status.name == "In review") | "\(.number) \(.title)"'
```

Two rules say what may run together:

- At most one card labelled `page` is in progress or in review.
- At most one card labelled `database` is in progress or in review, because two cards that raise the same database version would clash.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (`gh api` on the sub-issues endpoint). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: GitHub's **native issue dependencies** — the canonical, UI-visible representation. Add an edge with `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). GitHub reports `issue_dependencies_summary.blocked_by` (open blockers only — the live gate). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Frontier query**: list the map's open children (`gh issue list --state open`, scoped to the map's sub-issues / task list), drop any with an open blocker (`issue_dependencies_summary.blocked_by > 0`, or an open issue in the `Blocked by` line) or an assignee; first in map order wins.
- **Claim**: `gh issue edit <n> --add-assignee @me` — the session's first write.
- **Resolve**: `gh issue comment <n> --body "<answer>"`, then `gh issue close <n>`, then append a context pointer (gist + link) to the map's Decisions-so-far.
