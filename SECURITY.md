# Security policy

forge runs agents on text other people write and runs the code those agents produce, so security reports are welcome. [CLAUDE.md](CLAUDE.md) lists the guardrails; a way around any of them is a vulnerability. Examples:

- untrusted text (ticket, comment, PR or repo file) that reaches a shell command, a file path, a git ref or an agent's tool permissions;
- code from the sandbox or a worker reading or writing outside its worktree, or reaching a secret;
- something forge posts, commits or pushes without masking secrets or without your yes;
- a failed check, fetch or sandbox start that lets the action go on.

## How to report

Use the repo's Security tab, "Report a vulnerability". That keeps the report private. Please don't open a public issue or PR for it.

Say what you did, what you expected and what happened. A planted-attack test (see `tests/test_attack_*.py`) is the best proof.

## What to expect

This is a small project run by one person. I aim to reply within a week and to fix confirmed problems on `main`. There are no released versions to patch yet, so fixes go to `main` only.
