---
name: delivery-status
description: Preview a Groundly implementation plan for Claude-native delivery or read the current run state.
---

From the Groundly root, run `node tooling/factory/native/cli.mjs status`.
If the user supplied a committed plan path, use
`node tooling/factory/native/cli.mjs preview <plan>` with that path as one
literal argument. Report the scope or the exact blocking condition. This
skill is read-only. Keep builds, settings, publication and run state out
of its scope.
