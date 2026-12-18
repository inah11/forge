# Contributing to forge

Thanks for helping. forge runs agents on other people's text and runs the code they write, so every change is read closely. These rules keep that manageable.

1. **Claim the issue first.** Comment on the issue saying you'd like to take it, and wait for a reply before you start. Work on an issue may already be under way, and a PR for an unclaimed issue may be closed. No issue yet? Open one and describe the problem first.
2. **One issue, one PR.** Keep it to the change the issue asks for. Anything else you find goes into a new issue.
3. **Follow [CLAUDE.md](CLAUDE.md):** the threat model and guardrails a change must not weaken, and how work is done here.
   - Show a test that fails before your change and passes after it. For a security fix, the test is a planted attack (`tests/test_attack_*.py`).
   - Update README, `CHEATSHEET.md` and `forge help` in the same PR when behaviour changes.
   - Stdlib only.
   - Run the full suite: `python3 -m unittest discover -s tests`.
4. **Say how the PR was made.** If a coding agent wrote it, say so in the description, and confirm that you have read the whole diff and run the tests yourself.
5. **Security problems:** report them privately through the repo's Security tab ("Report a vulnerability"), not in a public issue or PR.
