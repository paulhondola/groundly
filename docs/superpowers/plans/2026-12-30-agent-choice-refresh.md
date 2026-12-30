# Agent Choice Refresh Fixes (`#170`)

**Rule files changed:** none
**Takes over:**
- #170: Refresh pressed while an older reading is under way, after the adapter changed
- #170: Refresh doesn't say that the list is being read when one is already shown

Fix two small follow-up defects from `#170` (`agent-choice: later`):
1. `OptionLists.get` can return an older adapter's in-flight options reading when a refresh or newer request arrives after `provider.install` changed.
2. `AgentPicker.svelte` only fades the Refresh button (`aria-disabled`) while refreshing an already-loaded list and never displays a live loading status message.

### Task 1: Scope in-flight `OptionLists` readings by adapter install

**Files:**
- `apps/server/src/groundly_server/modules/runs/application.py` (`OptionLists`)
- `tests/server/test_run_options.py`

- [ ] Write a failing unit test in `tests/server/test_run_options.py` reproducing the stale in-flight read race: start a slow `lists.get(CLAUDE, read)` for `install="adapter-1"`, then while it is still blocked call `lists.get(newer, read, refresh=True)` with `install="adapter-2"`. Assert that the second caller triggers a fresh read and receives the newer adapter's list (not the older adapter's list), and that when the older read later completes it neither overwrites `self._held` nor drops the newer adapter's cached entry.
- [ ] Keep concurrent callers for the **same** `provider.install` sharing one in-flight reading (`test_callers_at_once_share_one_reading` must stay green).
- [ ] Update `OptionLists` in `apps/server/src/groundly_server/modules/runs/application.py` so `self._reading` tracks the in-flight `(install, task)` pair (or checks `task_install == provider.install`), starts a new task when `provider.install` changed, and guards `_read`'s `self._held` write and `self._reading` cleanup so an outdated task never overwrites or removes a newer task's state.
- [ ] Run targeted checks: `uv run --locked pytest tests/server/test_run_options.py tests/server/test_run_handlers.py && uv run --locked --all-packages ruff check apps/server tests/server/test_run_options.py && uv run --locked --all-packages pyrefly check`.

### Task 2: Show live refresh status in `AgentPicker.svelte` and verify in browser

**Files:**
- `apps/ui/src/lib/runs/AgentPicker.svelte`
- `apps/server/src/groundly_server/static/` (rebuilt static SPA bundle from `apps/ui`)
- `tests/browser/test_agent_picker.py`

- [ ] Add a browser regression test in `tests/browser/test_agent_picker.py` that opens the picker after a model list is already loaded, holds the refresh options request, clicks `Refresh`, and asserts that an accessible `role="status"` message is visible inside the picker panel saying the list is being read (while keeping the button accessible name `"Refresh"`, `aria-disabled="true"`, and focus on `Refresh`), then releases the request and confirms the status clears and the updated list appears.
- [ ] Update `apps/ui/src/lib/runs/AgentPicker.svelte` so clicking `Refresh` while a list (or error cause) is already shown displays a clear `role="status"` loading message (e.g. `Reading what {agent.label} offers…` when an available agent is selected, or `Refreshing agents…` while re-reading unavailable/unread agents) without changing the `Refresh` button's accessible name or breaking keyboard/Escape focus behavior.
- [ ] Rebuild the static UI bundle and verify UI checks: `cd apps/ui && pnpm build && pnpm run check && pnpm run lint`.
- [ ] Run the targeted browser suite (`uv run --locked pytest tests/browser/test_agent_picker.py`) and check the rendered picker live in a browser (`orca browser` or Playwright against the rebuilt static bundle) to confirm the refresh loading state renders cleanly with zero layout jump or console errors.
