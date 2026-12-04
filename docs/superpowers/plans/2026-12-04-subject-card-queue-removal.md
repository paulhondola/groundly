# Subject Card Queue Removal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans for native execution. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — Remove a waiting topic-map run from its subject card.

**Architecture** — Match the card to its waiting map in the shared run store. Use the store's existing `remove(id: number): Promise<void>` action so the card and the queue panel use the same state.

**Tech stack** — Svelte 5, Vite Plus, jsdom.

**Spec** — [Subject card queue removal design](../specs/2026-12-04-subject-card-queue-removal-design.md).

## Global constraints

Keep the launch control disabled while queued. Scope the action to subject cards for queued maps and reuse the existing removal API.

## Review focus

- Multiple queued maps must have separate actions. Remove the selected ID and check the other card still shows its updated position.
- A running map keeps its existing mapping status. Confirm it has no Remove action.
- Confirm the action can wrap on narrow cards and remains available when a waiting map's provider is unavailable.

## Task 1 — Connect the card to the existing removal action

- [x] Add `removes a waiting map from its subject card` to `web/src/lib/views/__tests__/views.test.ts`. Mount the view with two queued maps and one active map. Check that the selected card's waiting button is disabled, that Remove posts its ID, that its launch button is restored, and that the other cards retain their queue and mapping states.
- [x] Run `pnpm test src/lib/views/__tests__/views.test.ts -t 'removes a waiting map'` from `web`. Expect a failure because the card has no removal button.
- [x] In `web/src/lib/views/SubjectsView.svelte`, match each card's queued map by kind and subject. Show the shared outline button with the label **Remove from queue** for that run and call `runStore.remove` with its ID.
- [x] Run `pnpm test`, `pnpm check`, and `pnpm build` from `web`. Review the card layout at a narrow width, then update the project graph with `graphify update .`.
- [x] Commit the reviewed source, test, design, plan, and built static assets on the feature branch.
