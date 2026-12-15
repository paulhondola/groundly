# Claude-native delivery pilot

Claude Code 2.1.339 and Node 26.15.0 were available when development started. The local fixture runs exercise repository state without calling Claude or GitHub mutations.

## Available commands

Run these from a trusted Groundly checkout.

```sh
node tooling/factory/native/cli.mjs status
node tooling/factory/native/cli.mjs preview docs/superpowers/plans/your-plan.md
node --test tests/integration/claude_native_delivery.test.mjs
```

Preview reads the current origin/main SHA without fetching it. Fetch the target separately if the SHA is missing locally. The target must contain the trusted Groundly review protocol. At the start of development, origin/main was c19f3db571e9dde9c0181b2ae03c87a706490949 and lacked that file. Recheck the target before an authorized pilot.

## Pilot acceptance

| Check | Evidence still needed |
|---|---|
| Implementation route | An effective Sonnet turn that actually invokes Opus Advisor, followed by a resume in the same isolated profile |
| CI route | An effective plain Sonnet turn in the intended environment with Advisor absent |
| Review route | Opus foreground coordination with ten sequential fresh contexts and evidence for the pinned candidate |
| Permissions | Prompt behavior on trusted local and GitHub commands in the isolated profile |
| Recovery | Interruption during a disposable task and observed included-usage reset behavior for both session and weekly limits |
| Live delivery | One independently authorized low-risk draft, fresh CI and review evidence, then readiness |

The admission and recovery libraries currently run in fixtures. The CLI exposes only preview and status while the live execution and remote publication paths are being developed. No billing settings or provider configuration were changed.
