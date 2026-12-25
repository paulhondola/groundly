# Feature Cards Board Setup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put the 24 cards, 10 components and 3 parked ideas of the design on the groundly board, linked and ordered as designed.

**Architecture:** One throwaway script outside the repository holds the issue texts. It reads keys, links, labels, priority and size from the design's card table, so the two can't differ. It creates issues with `gh`, reuses any whose title exists, and has a read-only `check` that compares GitHub with the design.

**Tech Stack:** `gh` 2.108 (`--parent`, `--blocked-by`, `gh project`), Python standard library.

**Spec:** [Feature cards for the rest of v2](../specs/2026-12-24-feature-cards-design.md)

This covers only the design's "Setting it up". `factory-component-cards` gets its own plan after 8c, 8d and 5b1 merge.

## Global Constraints

- The repository is public: no private path, course text or student data in an issue.
- No phase number in a new title. The body names the old phase once.
- Never change items Paul added to the board. Don't retitle 85, 87 or 89.
- Nothing is Ready at the end.

## Review Focus

- A run that stops halfway and is repeated creates no second issue.
- The board's automation adds, moves or closes something by itself.
- An issue text names a card that doesn't exist.
- Issue 77 or 78 loses text when it is edited.

### Task 1: The texts and a dry run

- [x] Write the script with every issue's text. `dry` prints them and creates nothing.
- [x] Run `dry`. Expected: 10 components, 24 cards (78 among them), 3 parked issues, every named card known, no private path, no phase number in a title.

### Task 2: One card as a trial

- [x] Create the labels `component` and `page`, the Factory component and `factory-component-cards`.
- [x] Wait a minute, then read both on the board. Expected: each once, in Backlog. If the automation did something else, stop and tell Paul.

### Task 3: Everything else

- [x] Save the present text of 77 and 78 outside the repository.
- [x] Run `create`. It creates the rest in dependency order, sets parents, links, priority and size, and turns 78 into `sandbox-leftovers` with its old text kept below.
- [x] Retitle 77, tick its `jobs.db` item and put it under Backup and sharing. Put 85 under Factory. Move PRs 74 and 94 to In progress.

### Task 4: Compare

- [x] Run `check`. Expected: every title, label, parent, "blocked by" link, priority and size matches the design, each issue is on the board once, and nothing is Ready.
- [x] Run `create` again. Expected: no new issue.
- [x] Add the card issue numbers to the design's table and commit.
