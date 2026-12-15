# Groundly delivery · pilot

One T3 Labs workflow drives a trusted Groundly checkout. It pushes branches and can open and mark PRs ready. Paul merges. The agents have your local permissions. Use a protected main branch and never run untrusted plans or simultaneous edits in this checkout.

## Install while idle

Use T3 0.1.16 or compatible with Workflows enabled. Register this checkout as a local project. Check that the server can run Git, gh and t3, gh can access paulhondola/groundly, and the target branch already contains the trusted ten-role protocol. Authenticate Claude Code with the subscription. Turn off extra usage and avoid API-key overrides. The workflow relies on your billing confirmation. It cannot verify your provider bill.

Run `node --test tests/integration/t3_delivery.test.mjs` with Node 26. Copy a reviewed version with `cp -i tooling/factory/deliver.ts ~/.t3/workflows/groundly-deliver.ts`. Never symlink to a branch. Keep T3 running and the machine awake.

**Before using the default**, set up a separate Claude provider instance with a separate CLAUDE_CONFIG_DIR. In that profile only, verify Sonnet can consult Opus using the native advisor, check `/advisor` after resuming, and confirm the shared settings checksum stays unchanged. Supply the verified instance ID and set advisorVerified only then. The workflow sends a status query, never the global setter. On the shared claudeAgent instance, the plain Sonnet route inherits any existing Claude settings.

## Start

Use a clean local branch based on the current origin/main. Commit the plan with unchecked Markdown tasks, each requiring a real change. Keep the approved baseline SHA, starting commit and checkout path exact. The run key identifies the authorization. Review the payload before starting. Change the example profile and plan path to match your own.

```sh
git fetch origin main
payload=$(jq -n --arg project "$(pwd -P)" --arg branch "$(git branch --show-current)" \
  --arg base "$(git rev-parse origin/main)" --arg start "$(git rev-parse HEAD)" \
  '{project:$project,branch:$branch,base:$base,start:$start,plan:"docs/superpowers/plans/my-plan.md",
    includedOnly:true,advisorInstance:"my-verified-profile",advisorVerified:true}')
t3 workflow start groundly-deliver --key "deliver-$(git rev-parse HEAD)" --input "$payload"
```

Defaults are sonnet-advisor for implement and remediate, sonnet for fix (CI) and opus for review. Override any field explicitly with sonnet, opus or sonnet-advisor. Without a verified profile set **both** implement and remediate to sonnet or opus. No automatic route changes. TokenEconomizer is optional.

For a batch replace branch, base, plan and start with `items`, an ordered array of those four fields per existing local branch. Add `requires: [59]` for merged prerequisite PRs. Every branch needs its own committed plan. The workflow switches branches sequentially and leaves the last checkout in place. It defers a stale base, missing dependency or clean item-specific block. Dirty or unaccounted work stops the batch. Inspect each ready PR before merging. Revalidate deferred plans against current main and submit only eligible items with a fresh key.

## Recover

Use `t3 workflow show RUN --json` for step results, thread IDs and the final summary. Answer under Needs You. Inspect the failed thread, `git status`, `git log`, remote branch and open PR before choosing retry, answering a question or switching Claude routes. Use `t3 workflow resume RUN` only for a paused run. Stop via `t3 workflow cancel RUN` and check that agents have actually stopped. A stopped run requires a fresh approval and reconciled input. Never reset dirty files. A missing review or changed head requires a fresh authorized review before readiness.

Set workflowOwnsResume only with T3 thread auto-resume disabled. One wait per confirmed absolute provider reset is allowed. If T3 omits a reliable timestamp or a turn is still active, manual intervention is required. No reserve or pacing. See T3 Usage for consumption. Agent timeouts and quota failures do not count as code fixes. CI and review fixes each get two rounds before asking.
