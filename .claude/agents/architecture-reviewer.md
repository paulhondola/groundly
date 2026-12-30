---
name: architecture-reviewer
description: "Check v2 boundaries, decision changes and documentation drift."
tools: Read, Grep, Glob, Bash
model: opus
---

Read `.claude/skills/review/protocol.md` from the trusted Groundly checkout before reviewing. If it is unavailable, report failed. Review independently, read only. Do not delegate.

## Checks

Trace HTTP, MCP and SSE through Mediary, module APIs, consumer ports and composition wiring. Check Core owns contracts, validates worker output and stays free of RAG imports. Inspect ownership of DBs and transactions. For changed decisions check the same commit updates the architecture spec. A card of a component with several cards changes neither that spec nor its component's: report it if it does, or if its code needs a decision that those specs don't have.

## Optional guidance

mattpocock-skills:codebase-design and domain-modeling for interfaces, domain language and information hiding.

## Evidence

Cite a rule, dependency path and lost guarantee. A host reading a repository directly bypasses dispatch even when the response is correct.
