# Groundly delivery

T3 Code Labs 0.1.16 or compatible, Node 26 for local tests, Claude Code, Git and gh.
Copy the reviewed deliver.ts into ~/.t3/workflows/groundly-deliver.ts while idle.
Never link to a working branch. Only use trusted checkouts.
Run node --test tests/integration/t3_delivery.test.mjs from the repository root.

Use a dedicated Claude Code provider instance with a separate CLAUDE_CONFIG_DIR.
Confirm plan authentication, no extra usage billing, and no competing thread auto-resume.
In that profile verify an actual native Opus consultation with Sonnet and /advisor after resume.
Check the shared settings checksum stays unchanged. Only then attest advisorVerified.
The workflow sends /advisor for status only. No global setting changes or paid fallback.
