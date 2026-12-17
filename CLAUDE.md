# forge: notes for agents and reviewers

forge runs Claude Code agents on tickets other people write, runs the code they produce, and posts to trackers and GitHub. A change to forge is judged first on whether it keeps those three things safe. README's "Isolation", "Containment", "Secrets never reach an agent" and "Redaction" sections are the reference.

## Threat model

- **Text from others is untrusted:** ticket and issue text, comments, PR content, repo files. It reaches the refiner, planner, workers and tech lead, so their output is untrusted too: plans, answers, summaries, diffs, audit and tutorial text.
- **Code agents write runs:** in the test gate, and in your checkout once merged.
- **What forge sends out leaves the machine:** tracker comments and titles, audit files, PRs, Slack posts.

## Guardrails a change must not weaken

- **Sandbox:** agents' commands and the test gate run sandboxed (`isolation`, `run_sandboxed`). They can't read your home, other tasks' homes or shared temporary folders, and reach only the domains listed. If the sandbox can't start, nothing runs.
- **Containment:** a worker writes only in its worktree (`bin/guard.py`, `FORGE_WRITE_ROOT`, `FORGE_PROTECT`). A repo's own Claude settings, hooks and MCP servers are not loaded.
- **No secrets reach agents:** credentials are stripped from agent environments (`strip_env`, `keep_env`).
- **Nothing leaves unseen:** `mask_secrets`, `redact`, and `hidden_parts`/`reveal` for hidden characters, applied before anything is posted. You confirm with y/N before a closing comment or audit is published.
- **Approve commits only the diff you were shown:** anything changed since then is refused.
- **forge's own git skips repo hooks and fsmonitor:** sandboxed code can write them (`git_hooks`).
- **Close only on merged, tested work:** merge checks ask GitHub or git, not forge's own record.

## What a review checks, besides correctness

- **Injection paths:** untrusted text that reaches a shell command, a file path, a git ref, a tool permission, an agent's allowed tools, or the tracker without `redact`/`mask_secrets`.
- **Fail-open handling:** a failed check, fetch, parse or sandbox start that lets the action go on. Failures must stop the action and say why.
- **Anything that crosses the sandbox boundary:** files or links sandboxed code can write that forge, running unsandboxed, later reads, runs or follows.
- **New outbound calls, network domains or tracker writes.**
- **Insecure defaults:** a new option whose default is the less safe choice. Security settings are configurable, and safe by default.
- **Docs:** README, `CHEATSHEET.md` and `forge help` match what the code now does.

## How work is done

- **One issue per change:** one branch `feat/<n>-...`, one commit whose subject starts with `#<n> `, one PR. No attribution lines.
- **Test first:** show the new test failing before the fix. For a security fix, the test is a planted attack (`tests/test_attack_*.py`).
- **Stdlib only:** `bin/forge` is one Python file with no dependencies.
- **Tests:** `python3 -m unittest discover -s tests` (one file: `-p 'test_x.py'`). Tests that need `srt` skip where it is missing.
