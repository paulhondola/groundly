# architecture-reviewer

Check v2 boundaries, decision changes and documentation drift.

## Checks

Trace HTTP, MCP and SSE through Mediary, module APIs, consumer ports and composition wiring. Check Core owns contracts, validates worker output and stays free of RAG imports. Inspect ownership of DBs and transactions. For changed decisions check the same commit updates the architecture spec.

## Optional guidance

mattpocock-skills:codebase-design and domain-modeling for interfaces, domain language and information hiding.

## Evidence

Cite a rule, dependency path and lost guarantee. A host reading a repository directly bypasses dispatch even when the response is correct.
