# forge cheat sheet

All commands run from `~/tools/forge`. `forge help <command>` (or `forge <command> --help`) explains any command; `forge status` ends with the one thing to do now; this sheet is for when you want the situation, not the command. Issues live in the tracker repo named in forge.json; code repos are the `repos` mapped there. Every commit is yours; agents cannot push, merge or touch main.

## After installing a new forge

Ctrl-C the running `forge loop` and start it again; it loads code once at start. `forge version` (and the last line of `forge status`) says when the loop is older than the install.

## Which Claude account forge uses

```
forge login
forge whoami
```
Forge has its own login, separate from the `claude` in your shell. Sign in once with the account that should pay for the agents; your own account stays whatever it is. `forge logout` then `forge login` to switch. `forge loop` refuses to start while forge is signed out.

## One ticket, start to finish

```
forge next 3
```
Refines, has the tech lead draft answers (Enter accepts, type to override, `h` leaves it for you, `q` stops; a draft holding hidden content cannot be accepted, type your own), re-refines, plans, walks you through planner questions. Stops at the plan.

```
forge refine post 3
```
Posts the reporter questions as one comment (asks first; shown exactly as posted; a question with hidden content is held back; if the tracker refuses the comment nothing is marked posted, so run it again), then shows each ticket edit the refiner proposed as a diff of exactly what would be written, with hidden characters, HTML comments and unrendered Markdown made visible. An edit that adds hidden content is not offered; for the rest `y` applies it and anything else skips it. The refiner itself can only read the tracker.

```
forge plan approve 3
forge status
forge loop
```
Approve, then CHECK THE REPO COLUMN of the `3--` rows (`android` or `server`), then start the loop. The loop picks up queued tasks within two minutes, so never approve with the loop running unless you have already checked.

While the loop runs: `forge status` ends with a `next:` line. Do what it says. The states that need you:

| state | meaning | you do |
|---|---|---|
| needs_human | tech lead reviewed, waiting for you | `forge review --open`; at its prompt: `m` merge, `p` PR only, `c` commit and push (no PR; `forge approve <id> --merge` later), `r` reject (asks tag + reason), `d` diff, `n` next, `q` quit |
| owner | a step only you can do (device, paid vendor, secret) | `forge owner run <id>`: checks the script against the repo and offers amendments, runs it, judges the JUnit evidence, approves on green (tasks that depend on it start then; if its code is in your own PR, mark it with `forge approve <id> --pr-url https://github.com/OWNER/REPO/pull/N` instead and they wait until that PR is merged); on red says why each test did not run, who got the media buttons and whether the app even had a MediaSession, and gives `--from N` to rerun only the device leg. Hand a code defect back with `forge plan extend KEY "..." --defect-in <subtask> --evidence tasks/<id>/evidence/logcat-final.txt --evidence tasks/<id>/evidence/media_session-final.txt` |
| withdrawn | an owner step whose criterion moved to a later ticket | nothing; set by `forge ticket close KEY --superseded-by NEW --reason "..."` |
| running, note `finished, not reaped yet` | the worker process has exited, but no tick has reaped it, so it is not reviewed yet | `forge why <id>` prints the worker's own report (not reviewed yet); `forge run` reaps it (not while `forge loop` runs: the loop does it on its next tick). The `next:` line says which |
| failed, note `worker: wrong repo / already done / blocked / needs decision` | the worker stopped without a diff and said why | `forge why <id>` prints the reason and the command; wrong-repo cases forge moves by itself |
| failed | environment or timeout, not code | read the reason in status, fix the environment, `forge reject <id> --tag env "reason"` |

Approve and merge in one go:
```
forge approve 3--app-room-database --merge
```
Commits as you, pushes, opens the PR, squash-merges, deletes the branch, pulls main.

A task that depends on another starts only when that one is **merged** (`forge status` notes `after api (PR not merged)`). The loop checks the PR itself. A task committed with no PR (`forge status` notes `committed, no PR`): `forge approve <id> --merge` (or `--pr` to open it only). If you merged some other way and forge does not notice: `forge approve <id> --merged`. A dependency in **another repo** must also be in your checkout of that repo, which the worker reads: until it is, the row says `after api (not pulled)` and `forge status` and the loop print the `git -C <path> pull --ff-only origin main` to run.

A comment or state change the tracker refuses (plan approved, the PR link, ready for review, owner-run PASS) prints `!! ... is NOT on KEY` with the text to post by hand; the local step still stands. Approve commits only what the saved diff showed. If the worktree changed since (your own edit too), it refuses: `forge review <id> --refresh` shows the diff as it is now, then approve. The tech lead does not look again.

Reject with a tag so the outcomes table stays honest:
```
forge reject 3--app-room-database --tag defect "what is wrong"
```
Tags: `defect` (code wrong; counts as a false accept if the tech lead had approved), `spec` (plan was wrong), `style`, `env` (not the worker's fault, not counted).

When every subtask of the ticket is approved:
```
forge ticket close 3
forge next 4
```
`ticket close` checks that every subtask is merged (with a PR or without), brings your main up to date with origin (with the audit on it stops, naming git's reason, when it cannot, instead of crashing after your `y`), checks every repo the ticket's subtasks live in, then runs each repo's tests on origin's main (nothing closes if any is red; the comment names each run), writes `docs/forge/<key>/audit.md` and `tutorial.md` (the ticket in plain words), shows them and the closing comment, and asks `merge? [y/N]`. On `y` it publishes them as their own PR and closes the issue; anything else publishes nothing, withdraws nothing and leaves the issue open. With no files to show (audit off or already committed) it still asks before posting the closing comment. Read them for secrets before you say yes. Nothing else closes issues. The ticket is marked closed only after the tracker accepted the close: if it refused, close stops, says so and names the retry (check the issue first, a timeout may have gone through); a retry does not post the closing comment twice or lose the audit PR link. If the tutorial step fails the audit still ships; see `logs/tutorial-<key>-*.log`.

A tutorial for a ticket closed earlier, or one you want redone (shown and confirmed the same way):
```
forge tutorial 3
```

## Before a device run

```
forge doctor android_device local_server
```
Phone attached and authorised, server answering, `adb reverse` in place. Each failure prints its fix. `forge owner run <id>` runs these itself first.

## When the chain stops early

| it prints | do |
|---|---|
| `stopping: a refinement question needs you` | `forge refine answer 3`, answer the ones marked NEEDS YOU, then `forge next 3` |
| `ignored N malformed ...` or `treated as NOT_READY` (refiner, planner or tech lead) | the model's reply had a part forge cannot use; it is kept in `refine.json` / `plan.json` (`_ignored`, `_ignored_questions`) and the log named in the message. `forge refine KEY` or `forge plan revise KEY "..."` asks again; `forge plan approve` stops until you do, or pass `--force` |
| `left for you (N)` after an answer round | each kept question is printed with what it needs; answer it yourself with `forge refine answer 3 N "..."` (or `forge plan answer 3 N "..."`), no agents run; then `forge next 3` for a refinement question, or `forge plan revise 3` for a planner question (it sends your answer; `forge next` would plan again from scratch without it). With no comment command the answers are kept in `plans/3/comments.md` for the agents |
| `the last verdict (NOT_READY) predates the answers posted after it` (end of `forge next`) | `forge refine 3`: it reads the ticket with those answers and judges again. `forge refine show 3` says `!! this verdict is out of date` while that is true (it knows from forge's own record; a comment someone else wrote is seen once forge reads the ticket) |
| `still NOT_READY after 3 round(s)` | `forge refine show 3`; if the questions are already answered, `forge refine accept 3 && forge plan 3` |
| `has open questions (ready=false)` on approve | `forge plan answer 3`, then approve |
| `PLANNER HAS N QUESTION(S)` | `forge plan answer 3` |
| `not passed to workers: …` (in plan.md, at `plan approve` or `plan extend`) | the planner put something in a top-level key forge does not hand to workers (only `context` and `decisions` reach them), or `decisions` was not an object; `forge plan revise 3 "put it in decisions"`. Rules for every subtask are under `## Decisions` in plan.md: read them before approving. At `plan extend`, new or changed decisions are not passed on (the new tasks keep the approved ones); put a rule the fix needs in its subtask |
| plan approved against the wrong repo | stop the loop, `forge plan withdraw 3`, `forge ticket 3`, `forge plan 3 --repo android` |
| a defect found after merge (owner live test) | `forge plan extend 3 "what broke" --defect-in sub1,sub2`; the loop picks up the new subtasks |

## The loop

Start: `forge loop` (foreground; leave the terminal open). Stop: Ctrl-C. It restarts only when a drop changes code the loop runs (tick, reap, workers, gate, review) or model tiers in forge.json; the drop will say so. Changes to prompts, `forge next`, `plan`, `status` never need a restart.

`forge run` is one tick by hand; useful to see what the loop would do right now.

## Reading status

Rows are grouped by ticket and listed in the order the planner meant them to run; closed tickets collapse to one line (`--all` shows them). Columns: state, task, repo, complexity/model it ran on (`*` = opus control arm), tech-lead reject rounds/red-test rounds, tech-lead risk, goal, and a note saying what the row waits for or what you do (`after b` = blocked on subtask b; `you: ...` = your move). `forge status --legend` prints the column key. `forge tui` shows the same tasks full-screen and live, with the selected task's goal, history and findings; it is read-only, so run the command in its `next:` line from another terminal (`?` lists the keys, `q` quits). Risk `high` is forced when an opus worker was reviewed by sonnet: read that diff yourself.

## Money and measurement

```
forge finance report
```
Notional API-equivalent spend per role and the outcomes table (false accepts, rework, cost by tier). Cells with n<10 say nothing yet.

## Secrets and safety

Agents and the test gate run sandboxed (default): no home folder, no network beyond `sandbox.domains` in forge.json. forge's own commits skip your git hooks unless `"git_hooks": true`. A gate that says `env ... nothing ran` is the sandbox failing to start; `forge doctor sandbox` says why. A test failing with `Operation not permitted` on a blocked path, or `host is not on the allow list`, is reported as `env` and needs an entry in `sandbox` (see README, Isolation), not `"isolation": "off"`. Every gate run starts with an empty home, so it downloads dependencies again, and so does each new task (each has its own home; `"sandbox": {"shared_home": true}` shares one, with a warning). Agents and the gate cannot read `/tmp` or your temporary folder; each task has its own `TMPDIR`, and on macOS a plain `mktemp` (or `mktemp -t x`) in a sandboxed command is made there too. A script that names a path outside it (`mktemp /var/folders/...XXXX`) still gets `Operation not permitted`: use `"$TMPDIR"`. A task that is `failed` with "a repository of its own": delete that folder in the worktree, then `forge reject`. `ticket close` tests a throwaway checkout, not your own.

Agents get only their role's tools: no MCP servers, claude.ai connectors, plugins, skills or repo settings (`"agent_mcp": true` loads the first three, with a warning). The tech lead has no web tools unless `"tech_lead_web": true` (also with a warning). `forge review --open` opens the diff, summary and review, not the worktree folder, unless `"review_open_folder": true` (also with a warning): an editor can run tasks the folder's files set. They cannot write into `.claude` folders (limits: commands can with `"isolation": "off"`, and in subfolders on Linux); change those yourself.

Workers, tech lead and the test gate get no `*_API_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD` variables. Paid-vendor live tests are owner steps; run them yourself with the key set via `read -s`. The guard hook blocks every git write by an agent. The dedicatee's name is redacted on every tracker surface.

## Recovery

```
forge clean <id>
forge clean --done
```
Removes worktrees (and branches for anything not approved). Safe after a merge.

If a worker is wedged: stop the loop, `forge reject <id> --tag env "wedged"`, `forge clean <id>`, start the loop.

If status looks wrong, the truth is on disk: `tasks/<id>/state.json`, `~/.forge/plans/<project>/<key>/plan.json`, `tickets/<key>.md`, `logs/`.

## Installing a drop

```
cp <new forge> ~/tools/forge/bin/forge
chmod +x ~/tools/forge/bin/forge
mkdir -p ~/tools/forge/forge
cp <new forge/tui.py> ~/tools/forge/forge/tui.py
```
Prompts go to `prompts/`, README and this file to the top level. The exec bit is lost on every copy; the chmod is not optional.
