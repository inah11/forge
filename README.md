# forge

Ten agents write the code. One human says yes or no.

![forge tui: the task list, one task's detail with the worker's summary and the tech lead's findings, and the key help](docs/forge-tui.gif)

*`forge tui`, the read-only dashboard. The tasks, summaries and findings are from a real run ([inah11/forge-demo#1](https://github.com/inah11/forge-demo/issues/1)), with task states rewound to mid-run for the recording; the loop badge and spend are not real.*

## A run, from issue to merged code

[![A forge run, from issue to merged code](docs/forge-demo.gif)](https://github.com/inah11/forge-demo/issues/1)

*A real run, sped up: about 20 minutes from issue to closed ticket. [inah11/forge-demo#1](https://github.com/inah11/forge-demo/issues/1) has every PR, review comment and the audit log.*

What happens in the demo:

1. `forge next 1 --auto`: a refiner checks that the issue is ready, and a planner splits it into three subtasks, each with named tests.
2. `forge plan approve 1`, then `forge loop`: each subtask goes to a Claude Code worker in its own git worktree. The tests run, then a tech lead on a different model reviews the diff. The second subtask's first attempt is rejected, because one of its tests passed before the change, and a stronger model reworks it.
3. `forge approve <id> --merge`: you read each diff and merge it, as yourself.
4. `forge ticket close 1`: the tests run on the merged code, an audit log and a plain-words tutorial are committed to the repo, and the issue closes with its PR list (not marked closed until the tracker accepted it).

## Why forge

- **Your Claude subscription, no API key.** Workers are Claude Code runs on a Claude login that forge keeps for itself.
- **No model reviews its own work.** Every diff is reviewed by a different model, one tier above the worker where there is one (opus work is reviewed by sonnet and always comes to you). A rejection sends the work back, one tier up.
- **Tests first, enforced at review.** The planner names a test for every production file. The reviewer rejects work that does not show the test failing before it passes; it is a model's judgement, so read the diff.
- **Sandboxed.** Agents' commands and the test gate cannot read your home folder, reach hosts you have not listed, or see your credentials. Attacks on this are kept as tests (`tests/test_attack_*.py`).
- **You are the only committer.** Agents cannot commit, push or open a PR. forge commits, as you, only the diff you were shown, and each closed ticket leaves an audit log in the repo.

## Quick start

[Install](#install-once-per-machine) (it needs Claude Code, git, Python 3, Node/npm for the sandbox, and `gh` or `twg` for the tracker), then:

```
forge login             # forge's own Claude login
forge doctor            # checks the setup and says how to fix what is missing
forge next <issue>      # refine and plan; then forge plan approve <issue> and forge loop
forge tui               # watch the tasks full-screen (another terminal)
```

## What it does

- **ticket** comes from your tracker through its CLI, run as you: GitHub Issues via `gh` (default) or Jira via `twg`. `forge ticket 41` / `forge ticket COS-123`, or implicitly by `refine`/`plan`. Agents never get these commands.
- **refiner** (sonnet, read-only) checks the ticket is ready: outcome, testable acceptance criteria, scope boundary, dependencies, contradictions in comments, references that resolve in the repo, size. Outputs READY/NOT_READY and questions, each tagged `reporter` / `tech-lead` / `platform`. `forge refine KEY` reads the ticket from the tracker each time it runs (once per command; a failed read stops it, it never judges an old copy), and `forge refine answer` re-reads it after posting, so the answers just given are in `tickets/KEY.md` and in the next refine. That overwrites `tickets/KEY.md`, as `forge ticket` does. A tracker with no view command keeps using the file and the comments forge kept. `forge refine post` puts the non-tech-lead questions on the ticket as one comment, after you confirm; it shows the comment exactly as posted (redacted, hidden characters, HTML comments and Markdown that does not render made visible) and holds back any question with hidden content. `forge refine show`, the summary at the end of `forge refine` and refine.md show the refiner's words the same way (hidden characters, HTML comments and Markdown that does not render made visible) and keep each field on one line, since a line break in them could fake a line of forge's own; refine.json keeps the original text. Questions are marked posted, and answers marked answered or passed to the planner, only if the tracker accepted the comment. If the tracker refuses the comment, the command stops and says so; check the ticket before re-running, since a timed-out comment may have gone through. On a tracker with no comment command (kind `none`, say) forge keeps the questions it would have posted, and every answer (the tech lead's and yours), in `plans/KEY/comments.md`, redacted as a posted comment would be, and gives that file to the refiner, the tech lead and the planner after the ticket text, so an answer reaches the next run; the questions are marked posted, and `forge next` does not re-read the ticket when there is no view command. A re-read of the ticket never touches that file. Nothing plans until `forge refine accept` (or `--force`). A malformed question in a fresh refiner reply (not an object; no number; an addressee other than `reporter`, `tech-lead` or `platform`; no text) is ignored, and so is a question list that is not a list; they are counted and kept under `_ignored` in refine.json, never deleted. A repeated number in a fresh reply is renumbered. Questions already stored are left as they are (they may be posted and answered), except entries forge cannot use at all, which move to `_ignored`. `forge next` stops after a run that ignored any, before more refiner runs. A reply with no `READY` or `NOT_READY` verdict counts as `NOT_READY` (never accepted by itself); what the refiner said is shown on the verdict line and kept as `_verdict_was`. Forge's own tracking fields (`_posted`, `_answered`, `_applied`, ...) in the model's reply, on questions and proposed edits, are dropped, so ticket text cannot make a question look already asked or answered, or an edit look applied. Ticket text is written by other people, so the refiner can run exactly one command, the tracker read (`gh issue view <key> [--comments] -R <tracker repo>`, the repo required, or `twg view <key>`); the guard refuses anything else, chains and substitutions included. It never changes the ticket itself: edits it wants come back as `proposed_edits`, and `forge refine post` shows each as a diff of exactly what would be written (after redaction) against the current text, with every hidden character (zero-width, bidi, tag and control characters), every HTML comment and Markdown that does not render (link reference definitions such as `[//]: # (...)`, links with no text) made visible. An edit that adds hidden content is never offered; hidden content already in the ticket is kept as it is. If the current text cannot be read the edit is skipped, since there is nothing to diff against. The rest are applied only when you press `y`.
- **planner** (read-only, strong model, runs once per ticket) reads the repo and writes a step-level plan: files, signatures, named tests with assertions, numbered red→green steps, complexity per subtask. Saved to `plans_dir` (default `~/.forge/plans/<KEY>/plan.{json,md}`), never inside a repo. **Nothing runs until you `forge plan approve KEY`.** Edit `plan.json` by hand or `forge plan revise KEY "feedback"` first. Your direct answers to its questions (`forge plan answer KEY N "..."`) go to the planner with the next `forge plan revise KEY`, once each; the feedback can be left out then. Rules every subtask of the ticket must follow (the tech lead's answers, exact error texts, names) go in the plan's top-level `decisions` object: `forge plan approve` and `forge plan extend` copy it into every task next to `context`, so each worker's prompt carries it as `PLAN-WIDE DECISIONS` and the reviewer reads it in the task's spec, and `plan.md` shows it under `## Decisions` for you to read before approving. forge passes on only `title`, `ready`, `questions`, `context`, `decisions` and `subtasks`: any other top-level key, or a `decisions` that is not an object, is named in `plan.md` and at `plan approve` (`not passed to workers: …`), which still goes ahead; fix it with `forge plan revise KEY "..."`. `forge plan extend` has no approve step, so new tasks keep the approved `decisions`: any new or changed decision in the planner's extension, and any other top-level key, is named (`not passed to workers: …`), not passed on.
- **workers** (one `claude -p` per subtask, each in its own `git worktree`) execute the plan's steps; they don't design. Model is chosen by the plan's complexity: low→haiku, medium→sonnet, high→opus. A rejected attempt re-runs one tier up. A PreToolUse hook blocks `git commit/push/merge`, PR creation and outbound POSTs. They finish by writing `FORGE_SUMMARY.md`.
- **tech lead** (read-only) has two jobs. It answers the refiner's and planner's questions from the decisions document, the P register, the repo and, only with `"tech_lead_web": true`, the web, and walks you through its proposals one at a time (`forge refine answer KEY`, `forge plan answer KEY`; `--auto` posts what it could source and shows you only what it could not). Its text is printed with hidden characters, HTML comments and unrendered Markdown made visible; an answer holding any is never accepted by Enter or `--auto`, and no answer with hidden content is posted or passed to the planner, including one you type. A proposal that is not an object, or has no usable number, is ignored and counted ("ignored N malformed tech-lead proposal(s)"); its question stays open for you. A reply with no JSON stops with the log named, and so does a planner reply with none. And it reviews every worker round, adversarially, always as a *different model one tier above the worker* (haiku→sonnet, sonnet→opus; opus work is reviewed by sonnet and forced to your desk, since there is no stronger model). It rejects on plan drift, missing red-before-green, weakened tests, invented APIs, and the design rules below, naming the principle and the line. REJECT feeds back and escalates the worker one tier, up to `max_rework_rounds`.
- **you** run `forge review --open` (the diff, summary and findings open in VS Code; not the worktree folder, see "Isolation"), then `forge approve` (commits with *your* git identity and signing config, pushes, optionally opens the PR) or `forge reject "reason"`. See "What approve commits" below.
- **scheduler** (`forge run` tick, or `forge loop`) keeps `max_workers` busy, kills workers over `worker_timeout_min`, reaps and reviews finished ones. Until a tick reaps it, a finished worker's task is still `running`: `forge status`, `forge why` and `forge tui` show it as `finished, not reaped yet`, `forge why` prints the worker's report from its worktree (read as the reap reads it, and marked not reviewed yet), and `next:` names `forge run`, or the loop when it is running (a second tick beside the loop could reap twice). These commands only read. A task starts only when the tasks it depends on (same ticket) are merged into the branch workers start from: `forge status` names what it waits for, and each tick checks the PR on GitHub (or, with no PR, whether the branch's changes are in origin's base branch). Work merged some other way: `forge approve <id> --merged`. `--merged` is refused while the task's own PR is open. A dependency in another mapped repo must also be in your own checkout of that repo, because a worker reads the other repos from there: until it is, the task waits as `not pulled`, and the tick and `forge status` print the `git -C <path> pull --ff-only origin <base>` to run (forge never pulls your checkout for you). The first time it sees the dependency merged, forge fetches that repo and fixes the commit your checkout must hold, so one pull is enough; if that fetch fails the task stays queued and says why. A worker's start fetches the base branch first; if that fails the task stays queued, `forge status` says why, and the next tick tries again.

Everything runs on whichever Claude Code login is active on the machine. No API key. Commits carry nothing but your identity. Tracker writes (comments, labels/transitions, issue creation) are made only by forge's own code through your CLI, never by an agent.

## Tracker: GitHub or Jira

`forge.json → tracker.kind`: `github` (default, uses `gh`), `jira` (uses `twg`), or `none` (local markdown tickets only). Presets are built in; any field can be overridden (`view`, `comment`, `transition`, `create`, `states`, `key_pattern`, `commit_prefix`).

| step | GitHub (`gh`) | Jira (`twg`) |
|---|---|---|
| `forge backlog approve` | `gh issue create` per story, dependencies as `#N` | — (tickets already exist) |
| `forge refine post KEY` | issue comment with open questions; `gh issue edit` per proposed edit you accept | ticket comment; proposed edits printed for you to paste (no edit command yet) |
| `forge plan approve KEY` | label `in progress` + comment | transition → In Progress + comment |
| `forge approve <task>` | comment with branch; commit `#41 …`, branch `feat/41-<subtask>` | comment; commit `COS-123 …`, branch `feat/COS-123-<subtask>` |
| last subtask approved | label `in review` + summary | transition → In Review + summary |

GitHub keys are issue numbers (`41`); Jira keys are `COS-123`. `require_key: false` allows free-form ticket ids with `tracker.kind: none`.

GitHub needs `tracker.repo` (`owner/name`): every `gh` call gets `-R` because forge does not run inside a repo. All of a project's issues live in that one repo, even in a multi-repo project, so `#N` is unambiguous and `tickets/N.md` never collides. A commit in a different code repo is prefixed `owner/name#N`, which GitHub links back to the issue. `forge backlog approve` creates the labels it uses (`forge`, `in progress`, `in review`) first, stops on the first failed issue create, and refuses to run twice (that would duplicate issues). Comments and state changes forge makes on the way (plan approved, the PR link at approve, ready for review, owner-run PASS) do not undo the local step when the tracker refuses them, but forge then prints `!! ... is NOT on KEY` with the text to post by hand (secrets masked), or `!! KEY was NOT moved to <state>`.

## Discovery (product team) — for projects that have no tickets yet

`forge discover decisions.md --project NAME` runs five roles over a decisions document (D = decided, P = proposed, Q = open):

- **product** (opus): pass 1 returns at most eight blocking decisions, merged and ordered by what they unblock, each with the options the document already contains and a stated default if you defer it. Nothing else runs until they're answered. `forge discover answer NAME` walks them one at a time (number picks an option, `d` defers to the default, `s` skips, or type an answer) and writes the `## ANSWERS` section into the document; re-run `discover` and it proceeds. Pass 2 writes epics → stories with acceptance criteria, dependencies, complexity, target repo, and `forgeable` vs manual (choose a voice by ear, test on your headphones). Stories that would need a guess are listed as deferred, not written.
- **architect** (opus): ADRs, invariants with how each is enforced, a `CLAUDE.md` per repo written as rules, scaffold stories, risks (UNVERIFIED for anything it can't confirm exists).
- **qa** (sonnet): what proves each story, which need you on a device, cross-cutting suites, untestable acceptance criteria called out.
- **finance** (sonnet): run-cost range from the document's own figures with their dates, build-cost estimate, agent-spend ledger summary, drift, stale prices to recheck, and a one-minute report.
- **challenger** (sonnet, adversarial): contradictions with D items, P items treated as decided, scope creep, missing stories, untested invariants. REVISE blocks approval unless `--force`.

When the challenger says REVISE, `forge backlog resolve NAME` walks its findings, missing stories and questions one at a time: `a` accepts the proposed fix as a decision, `d <reason>` dismisses it (the challenger is told and must not raise it again), `?` asks the challenger to expand that one item in a few lines, or type your own decision. Decisions are appended to the document under a dated heading; one more `discover` run folds them in.

Each story carries a `repo` tag; forge plans, runs workers and reviews inside that repo's own worktree with that repo's `test_cmd`. `repos` entries may be a path or `{path, test_cmd, lint_cmd}`.

Output lands in `~/.forge/plans/_discovery/NAME/` (`backlog.md` to read; JSON per role). `forge backlog approve NAME` creates the issues on the tracker in build order (dependencies resolved to real numbers), writes `tickets/<key>.md`, and puts `CLAUDE.md` into each repo in `forge.json → repos` (existing files left alone unless `--overwrite-claude-md`). Then the normal loop: `forge refine 41`, `forge plan 41`, …

## Forge's own Claude login

Forge signs in to Claude on its own, separately from the `claude` login in your shell or editor. `forge login` opens the usual browser sign-in and stores the result in forge's own config directory (`claude_home` in forge.json, default `<forge>/account`); every agent forge starts (worker, tech lead, planner, refiner, test gate) runs with `CLAUDE_CONFIG_DIR` pointing there, so whichever account you are using yourself, forge bills the account it was signed in with. `forge whoami` says which, `forge logout` then `forge login` switches, `forge doctor` and `forge loop` refuse to start agents while forge is signed out. Nothing of forge's lives in that directory: tasks, plans, logs, audits and the repos are forge's own files and read the same under any login. Credentials and API keys in your shell are stripped from agent environments as before, so a key in your profile cannot silently take over from the login.

## Identity: one machine, two lives

`forge.json → identity {name, email, signingkey, gpgsign, ssh_key}` pins author, committer and signing for every commit forge makes, as `git -c` flags, so the directory's git config cannot leak the wrong identity into a commit. `forge init` shows what git would resolve for each repo next to what forge will use and flags a mismatch. `ssh_key` (or `ssh_command`) sets `GIT_SSH_COMMAND` for pushes so the right key is used. `tracker.gh_user` pins the `gh auth login` account; forge runs `gh auth switch --user` before every tracker call. forge stops while `identity` is still the example's: the name `Your Name` or an `@example.com` address. Set your own, or remove the block to use git's.

Set per forge copy: a work copy carries your work identity and `gh_user`/`twg` as appropriate; the personal copy carries yours. Belt and braces: also add `includeIf "gitdir:~/projects/personal/"` to `~/.gitconfig` so manual commits outside forge get the right identity too.

## Containment

A worker can write only inside its own worktree: the guard hook blocks Write and Edit outside `FORGE_WRITE_ROOT` and any shell command that names a mapped repo's main checkout (`FORGE_PROTECT`), on top of the git write, PR and outbound-POST blocks. A worker whose file lives in another repo is told to say so and stop; the owner then moves the task with `forge reject <id> --tag env --repo NAME "..."`. Plans may set `repo` per subtask, and `forge plan approve` warns when a subtask's text names a different mapped repo from the one it is assigned to.

## A worker that stops without a diff says why

A worker that cannot make the change writes `NO_CHANGES: <kind>: <detail>` as the first line of its summary, with kind one of wrong-repo, already-done, blocked, needs-decision. Forge acts on it at reap time: wrong-repo naming a mapped repo moves the task there and re-queues it with no human involved; the others land in `failed` with the reason in the status note, and `forge why <id>` prints the worker's words, what the guard blocked, and the one command that moves the task. Workers that forget the line are classified from their log and summary as best forge can.

## Redaction

`forge.json → redact {term: replacement}`: applied to everything forge sends to the tracker (issue titles, bodies, comments) and to `CLAUDE.md` files it writes into repos. Local plans, tickets and logs keep the original text. Use it for a name that must stay off public or vendor-visible surfaces.

## Terminal output

Everything forge prints on stdout and stderr, and the questions it asks you, shows each character a terminal would obey or not display (escape codes, bell, backspace, carriage return, bidi controls, zero-width space and other invisible characters) as `<U+XXXX>`: agent-written text, tracker errors, an owner step's output, crash tracebacks. Tab, newline, accents, symbols and the three characters ordinary writing needs (U+200C and U+200D, the joiners in Persian, Hindi and emoji, and U+FE0F, the emoji selector) are unchanged. A colour code from an owner step's own program shows as `<U+001B>[32m`. What a tracker says when it refuses a request (create, read, comment, status change, edit, close) is printed on one line, as forge's own message followed by the tracker's words, cut at 200 characters (300 for a failed read; what `gh issue close` prints is not cut); a tracker error can echo ticket text other people wrote, so a line break or a long run of spaces in it cannot fake a line. Files and task logs keep the original text, except refine.md, which is written as `forge refine show` prints it. A program forge starts with your terminal attached, such as your editor, writes to it itself and is not filtered. `forge tui` has its own filter and shows those three characters as codes too.

## Finance

Every agent run (refiner, planner, worker, reviewer, discovery roles) is appended to `finance/ledger.jsonl` with model, tokens and the notional USD Claude Code reports (on a Max seat this is quota, not a bill, but it is the right proxy). `forge finance report` prints spend by role, model and ticket, plus each discovered project's run-cost range, drift and stale facts; `--post` sends it to Slack. The hourly digest carries today's spend; put `forge finance report --post` on a weekly cron for the standing report.

## Isolation: agents and tests run sandboxed

Agents act on text other people write, and the test gate runs code agents have edited. Both run sandboxed by default; nothing needs configuring for that.

| | What runs it | 
|---|---|
| Commands agents run (Bash) | Claude Code's built-in sandbox |
| forge's test and lint gate | Anthropic's sandbox runtime, `srt` |

Inside the sandbox:
- Your home folder (SSH keys, tokens, browser data) is unreadable, and so are forge's own folder and Claude login wherever they are, except the task's worktree, its git history, the task's sandbox home and what you list in `allow_read`. So are the temporary folders other programs and sessions use (`/tmp`, `/var/tmp`), apart from the task's own. On macOS so is your whole per-user folder under `/var/folders` (your temporary files, every application's caches and the data of system services), apart from the one cache file Apple's `git` and `python3` need. That file is read-only to sandboxed code, since your own `git` and `python3` use it to decide which program to run; so that Apple's tools find every tool in it and print no `couldn't create cache file` errors, forge fills it itself, outside the sandbox (`xcrun --find` for each tool of the developer folder, a fraction of a second), when it first starts a sandbox and again whenever the file has changed since, as when macOS resets it during a long `forge loop`. A lookup with another SDK or toolchain than the default (`xcrun --sdk iphoneos`) can still print that error; the command still succeeds. Apple's `mktemp` makes the path of a plain call, and of `-t`, in that per-user folder and ignores `TMPDIR`, so on macOS forge puts a small `mktemp` of its own first on `PATH` inside the sandbox (the gate and agents' commands, in `sandbox/bin` in forge's folder, which sandboxed code can read and cannot write): a call with no template is made in the run's own `TMPDIR`, and a call with a template or a `-p` folder runs as written. If another `mktemp` comes next on your `PATH` (GNU's, from Homebrew's `gnubin` or Nix, which uses `TMPDIR` itself), it gets every call unchanged. The per-user folder itself stays closed: a script that names a path there still gets `Operation not permitted`. The agent's Read tool is limited to its working folders the same way.
- Writes go to the worktree and a sandbox home inside forge, which holds the npm, Gradle and Android caches. Each task has a home of its own (`sandbox/t/`), shared by its worker and its tech-lead review, which other tasks can neither read nor write; it is removed once the task's worktree is gone (`forge clean`). So each task downloads its dependencies again, and `copy` entries are copied for each. Roles without a task use `sandbox/home`. `"shared_home": true` puts every task back in that one home: faster, but what one task leaves there can run in another, and `forge status` and `forge doctor` warn about it. Each home also has its own temporary folder, `/tmp/fg<your uid>-<hash>`, which is the commands' `TMPDIR` and goes with the home. Each gate run gets a new home of its own (also its `HOME`), holding only your `copy` and `files` entries, which agents cannot read or write and which is removed afterwards, so an init script or `.npmrc` left by an agent or an earlier run cannot decide a result. The price: every gate run downloads dependencies again, from the listed domains.
- The working folder's `.git` and each submodule's are not writable, so tests cannot plant hooks or point git elsewhere, and a sandbox home cannot be removed or replaced from inside. Which git history a worktree may read comes from forge's repo list, never from files in the worktree.
- No network except the domains you list.
- The tool cache folders, a plain git config and `sandbox.env` are set for sandboxed commands only (agents' commands get them through `CLAUDE_ENV_FILE`). Claude Code and `srt` themselves run unsandboxed and are not pointed at anything a sandbox can write.
- A repo's own Claude settings are not loaded (in either isolation mode), so they cannot loosen this. That also stops Claude Code loading the repo's `CLAUDE.md`, so forge passes agents the `CLAUDE.md` files and `.claude/rules/*.md` as committed on the base branch (origin's copy, which worktrees are built from, when there is one): the root file first, then the rules, then subfolders from the top down, up to 100 KB. Uncommitted edits and `CLAUDE.local.md` are not passed, and `@file` imports are not expanded (agents can read the file).
- forge's own git, which runs unsandboxed, skips repository hooks and fsmonitor, since a hook can run files a sandbox wrote (`.husky`, a pre-commit config). This includes your commit hooks on `forge approve` and `forge ticket close`; `"git_hooks": true` in forge.json runs them again. Your own scripts under `forge owner run`, and the editor `forge review --open` starts, keep your hooks. For a branch with Git LFS files, forge runs `git lfs push` itself before it pushes (the skipped pre-push hook would have), and pushes nothing if that fails. Without `git-lfs` installed it pushes and warns. git-lfs sends large files where a `.lfsconfig` in the checkout says (`lfs.url`), and sandboxed code can write one, even one a diff does not show: forge pushes nothing when the `.lfsconfig` in the worktree, or the one committed on the branch, is not the one on the base branch, or is not a regular file, says so, and gives you the `git push` to run yourself once you have read the file.
- If the sandbox cannot start, nothing runs: the gate reports `env` and says why. A failing run also reports `env`, so no worker is sent to change code over it, when the sandbox clearly refused something: a host that is not listed, a port or socket, or "not permitted" on a path it blocks. Anything a test can print by itself, a failed DNS lookup included, stays `red`.

**Publishing a task you approved without a PR.** `c` at the review prompt (or `forge approve <id>` alone) commits and pushes but opens no PR, and a failed push, PR or merge leaves the task approved the same way. `forge approve <id> --pr` or `--merge` then works on it: it pushes again if needed, opens the PR (an open one is reused) and, with `--merge`, squash-merges it, with the commit's own subject and body. It first checks the branch holds exactly the one commit you reviewed, on the head you reviewed, else it pushes nothing; `-m` is refused, since the commit is made. `forge status` and `forge tui` name the command when a task waits for it.

**What approve commits.** Only what the saved diff showed. The diff is taken after the test run, so files the tests wrote are in it, and forge records what the worktree would commit at that moment. If anything differs at `forge approve` (an edit, a new or deleted file, a mode change, a commit), it refuses and commits nothing. To accept the worktree as it is now, your own fix included, run `forge review <id> --refresh`: it takes and shows the diff again, and approve works. The reviewer does not run again, so its verdict is marked as being about the earlier diff; while it is still reviewing, `--refresh` is refused. Tasks that were waiting before this change need one `--refresh`. Two limits: with `"git_hooks": true` your own commit hooks can still change what is committed, and ignored files are neither shown nor committed.

**A repository inside a worktree.** Sandboxed code can make a folder with a `.git` of its own, and any git that enters it, as you, would run what its config names. forge stops a task whose worktree holds one (`failed`, with the folder named; at `forge approve` too, since the tests and the reviewer write there after the diff is taken), and its git does not enter a nested repository (`diff.ignoreSubmodules`). Remove the folder, then `forge reject` the task: nobody has reviewed that round, so `forge review` shows only why and `forge approve` waits until a round has run again. The diff you review is made with `--text`, so a `.gitattributes` line cannot turn it into "Binary files differ"; a real binary file shows as its bytes. A file git cannot diff is named in `patch.diff` with the reason; if git itself fails, forge stops. `forge review` prints control and invisible characters in the agents' text and diff as `<U+XXXX>`, so they cannot erase or conceal lines in your terminal.

**The test run at `forge ticket close`** covers every repo the ticket's subtasks live in (owner steps without a PR and withdrawn subtasks add none). Every repo is checked first, then each one's tests run, and nothing closes if any is red, or if a subtask's repo is no longer in forge.json; the closing comment names what ran in each repo. Each run happens in a throwaway checkout of origin's base branch (the local one if there is no origin; nothing closes if the fetch fails, or if your local base branch has commits that are not on origin, or, when the audit is on, if `git pull --ff-only` could not bring your base branch up to date, since the audit is written into that checkout: close stops before writing anything, shows git's reason, and says to do what git says (commit or stash your own changes, move aside untracked files it names) or set the upstream with `git branch -u origin/<base>`), not in your own checkout, so what a test leaves behind (ignored files, `node_modules`) is thrown away. Whatever a run leaves running is stopped when the run ends, as long as it stays in the run's process group; a process that starts its own session can outlive it. `kill` and a closed terminal stop a run too (`nohup` keeps it going, as before).

**What an agent loads.** Only what forge gives it, with isolation on or off:
- Built-in tools: the role's list, nothing else (the tech lead's WebSearch and WebFetch only with `"tech_lead_web": true`). The roles that only read (refiner, planner, tech lead, reviewer, discovery) have no Edit or Write.
- No MCP servers, claude.ai connectors or plugins (synced, installed, or in the account's `skills` folder), even if forge's Claude account has them: they run outside the sandbox. Only what is built into Claude Code stays. `"agent_mcp": true` loads them again, and `forge status` and `forge doctor` warn about it. Loading is all it does: a connector tool still has to be allowed in the settings of forge's account.
- No repo settings, so a `.claude/settings.json` or `.mcp.json` in a repo or worktree starts nothing. No skills.
- No writes into a `.claude` folder, because your own Claude Code runs what it names when you open the code. The guard refuses Edit and Write there, and the sandbox refuses commands. Two limits: with `"isolation": "off"` there is no sandbox, so commands can still write there; on Linux, which has no path patterns, the sandbox covers only the top-level folder, not one in a subfolder. A task that changes agents, rules or skills is yours to do by hand. A dependency that ships a `.claude` folder inside a worktree cannot be unpacked there.

**Files in your repos.** Sandboxed code writes there, so when forge itself reads or writes in a worktree or a main checkout (the worker's `FORGE_SUMMARY.md`, seeded files, owner-run evidence, the audit and tutorial, `CLAUDE.md`, decision documents) it follows no link. It skips such a file and says so, or stops when it would have to write through one. A seeded file that is a link, even one you made, is not copied.

**Prerequisites** (forge does not ship them):

| Platform | Needed |
|---|---|
| macOS | `npm install -g @anthropic-ai/sandbox-runtime@0.0.83` (Node 22.12 or later). The sandbox itself is built into macOS. |
| Linux | the same, plus `bubblewrap`, `socat` and `ripgrep`. Not yet tested with forge. |

`install.sh` offers to install `srt` on its second run, once setup got through; `forge doctor` checks it is there and warns about a version other than the tested one.

forge refuses to open to a sandbox any folder that holds your home folder, forge's Claude login or forge's own folder, so keep forge outside the repos it works on. A wrong type in `sandbox`, such as a string where a list belongs, stops forge. If something in `sandbox/` is locked so that forge cannot clear it, forge stops and says what to remove.

**forge.json.** `isolation` is `"sandbox"` (default) or `"off"`; `off` runs everything with your file and network access, and `forge status` and `forge doctor` warn about it. (`"user"`, a separate macOS user, is not available yet.) The `sandbox` keys, all optional:

| Key | Meaning |
|---|---|
| `domains` | hosts commands may reach |
| `local_network` | allow localhost ports (Gradle needs it; it also exposes your local services) |
| `allow_read` | folders under your home to open, read-only (toolchains, SDKs). Bash and the gate only, not the Read tool. |
| `deny_read` | further paths to hide, outside your home |
| `env` | variables for agents' commands and the gate (a `~` that starts a path is expanded, here and in `files`) |
| `copy` | `{"source": "path in sandbox home"}` (source absolute or `~`): copied fresh for each gate run; in the agents' home, whatever is missing is added, however deep, each file whole or not at all, and what is there is kept |
| `files` | `{"path in sandbox home": "text"}`: written there |
| `shared_home` | `true` gives every task the same sandbox home, keeping its download caches (default `false`; warned about) |

An npm project:
```json
"sandbox": {"domains": ["registry.npmjs.org"], "env": {"PUPPETEER_SKIP_DOWNLOAD": "1"}}
```
(The last entry only if a dependency downloads a browser at install time and the tests do not need it.)

A Gradle or Android project on macOS (use your own JDK paths; `/usr/libexec/java_home -V` and `~/.gradle/jdks` list them):
```json
"sandbox": {
  "domains": ["services.gradle.org", "plugins.gradle.org", "plugins-artifacts.gradle.org",
              "repo.maven.apache.org", "repo1.maven.org", "dl.google.com", "maven.google.com"],
  "local_network": true,
  "allow_read": ["~/.gradle/jdks", "~/Library/Android/sdk"],
  "env": {"JAVA_HOME": "/Library/Java/JavaVirtualMachines/temurin-17.jdk/Contents/Home"},
  "copy": {"~/.gradle/wrapper/dists": "gradle/wrapper/dists"},
  "files": {"gradle/gradle.properties": "org.gradle.daemon=false\norg.gradle.java.installations.paths=~/.gradle/jdks/<jdk>/Contents/Home\n"}
}
```
`copy` brings in the Gradle distribution you already have, so `github.com`, where its download redirects, need not be allowed.

**What the sandbox does not cover**
- The gate runs in the task's worktree, which agents write. Files git ignores there (`node_modules`, `build/`) can sway a result and never show in the diff.
- Tests that need Docker (Testcontainers) fail in it: Docker access would give a test your whole machine. Exclude them from `test_cmd` and run them yourself.
- The refiner's one tracker read (`gh issue view` / `twg view`) runs outside it, because it needs your login; the guard allows only that exact command.
- The tech lead has no WebFetch or WebSearch unless forge.json sets `"tech_lead_web": true`, with isolation on or off, because `domains` does not limit them: with it on, the tech lead, which reads ticket text other people wrote, can fetch any page. `forge status` and `forge doctor` warn while it is on. Without them, a question that needs an outside fact comes back marked NEEDS YOU.
- `forge review --open` opens the diff, the summary and the review as files, and not the worktree as a folder: an editor that opens a folder may run what the folder's files configure, and sandboxed code writes those files (VS Code ran a `.vscode/tasks.json` task set to run on folder open, as soon as the folder was opened, with nothing clicked; checked by hand on 1.151.1). `"review_open_folder": true` in forge.json opens the worktree too, so that the Source Control view shows the diff; `forge status` and `forge doctor` warn while it is on.
- Owner steps (`forge owner run`) run unsandboxed, with your devices and files.
- Each listed domain can receive data; list only what the build needs.

## Install (once per machine)

```
git clone https://github.com/inah11/forge.git && cd forge
./install.sh            # first run: creates forge.json from forge.example.json
# edit forge.json (see below)
./install.sh            # second run: writes hook settings, checks claude + git and your repos, then offers srt (once)
export PATH="$PWD/bin:$PATH"
```

You need Claude Code, git, Python 3, Node/npm (for `srt`, the sandbox runtime that `install.sh` offers to install) and, for the GitHub tracker, `gh`. Then `forge login` and `forge doctor`.

In `forge.json` set `repos` (each with a `path` and `test_cmd`), `tracker` and `identity`, replacing the example values. Also there: `lint_cmd`, `allowed_bash` (prefix patterns the workers may run), `max_workers` (3 is right for one Max seat), `plans_dir` (where plans live, outside any repo), `models` (per-role/tier; aliases `opus|sonnet|haiku` or full model ids), `slack_webhook` (optional).

## What do I do now?

`forge status` ends with a `next:` line computed from the task states. The whole table: `needs_human` → `forge review --open`, then `forge approve <id> --merge` or `forge reject <id> --tag …`; `failed` → read `tasks/<id>/gate.log`, fix, `forge reject <id> --tag env "retry"`; `owner` → do it yourself, then `forge approve <id>`; a task approved but committed with no PR that others wait on → `forge approve <id> --merge` (or `--pr`); everything of a ticket `approved` and merged → `forge ticket close N`, then `forge next N+1`. Loop glyphs: `▶` started, `⋯` reviewing, `↺` sent back (automatic), `●` yours, `✗` failed. Only `●` and `✗` need you.

## One command per ticket

`forge next KEY` runs refine → tech-lead answers (you confirm each) → re-refine → accept → plan → tech-lead answers to planner questions → revised plan, and stops at the one gate that is yours: `forge plan approve KEY`. It also stops whenever a question needs a decision only you can make (a secret, money, scope). After approval the loop does the rest; `forge approve <task> --merge` squash-merges the PR and pulls main; `forge ticket close KEY` checks every subtask is approved and merged, runs the repo's test command on origin's main (where the merged work is), and closes the issue with the PR list.

## Design rules the pipeline enforces

TDD by construction: the planner must name a test for every production file and order the steps red → green; the worker records both runs; the tech lead rejects without them. SOLID as concrete cues, not an acronym: one reason to change per class; vendor SDKs behind a port the domain owns, used from one adapter package only; collaborators by constructor, as interfaces where more than one implementation is plausible; variation by extension where the spec says a set will grow; test doubles that honour the port's contract; narrow interfaces; records across boundaries. Owner-only steps (a paid live run, a device test) are their own subtask with `owner: true` and no worker.

## Secrets never reach an agent

Workers, the tech lead and the test gate run with your environment minus anything that looks like a credential (`*_API_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `AWS_*`, …). A paid-vendor key such as `JEV_API_KEY` is therefore invisible to every agent even though it is set in your shell; live tests are run by you. `forge.json → strip_env` adds names, `keep_env` whitelists one.

## Gate, rounds and what is measured

- **Test gate before any reviewer.** When a worker finishes, forge runs the repo's `test_cmd` (then `lint_cmd`) in the worktree itself. Red goes straight back to the *same* model and session with the failure tail as feedback; no reviewer tokens are spent on a red tree. Red rounds have their own cap (`max_red_rounds`, default 2) and never escalate the tier; past the cap the task waits for you with reason `tests_red`. An environment failure (command not found, Docker not reachable, dependency resolution, Gradle daemon) is detected by exit code and pattern, counts toward nothing, and parks the task as `failed`; `forge reject <id> --tag env "retry"` re-queues it once the environment is fixed.
- **Only a reviewer REJECT escalates** one tier, up to `max_rework_rounds`. Reviewer output that cannot be parsed is recorded as `UNPARSED`, not approved, and comes to you.
- **Every round is logged** in `tasks/<id>/state.json → round_log`: model, gate result, reviewer model, verdict, risk, finding count, cumulative cost. Each round's review is kept as `review.r<N>.json`.
- **Your review** is stamped from the first `forge review <id>` of a sitting to `approve`/`reject`, capped at 45 minutes, and reported as *elapsed*, not attention.
- **`forge reject` requires a tag**: `defect` (the code is wrong; after a reviewer APPROVE it is recorded as a false accept), `spec` (plan or ticket changed), `style`, `env`. The false-accept rate is a lower bound: it cannot see what you approved without noticing or what surfaces after merge.
- **Control arm.** `opus_control_rate` (default 0.2) starts that fraction of low and medium subtasks on opus at random, flagged `control`, so tier cost can be compared on observed runs rather than a counterfactual estimate. Set 0 to turn it off.
- **`forge finance report`** prints an outcomes table per arm × complexity: n, first-pass accept, escalations, red rounds, false accepts, cost per subtask, median elapsed review. Cells with n < 10 are marked insufficient; tasks approved before round logging existed are excluded and counted.

## Cost model

One expensive call per ticket (planner, opus) buys cheap execution: haiku/sonnet workers that follow numbered steps, sonnet review. Quota goes where judgement is needed. Escalation on reject means a cheap failure costs one extra cheap run, not a bad merge. Mark a subtask `high` in the plan if you want opus from the start.

## Rules baked in

- **Tracker key everywhere**: branch `feat/<key>-<subtask>`, commit and PR title start with `#41` / `COS-123`, so GitHub and Jira link them automatically.
- **TDD**: worker must show a red run before a green run for every acceptance check in `FORGE_SUMMARY.md`; reviewer rejects without that evidence.
- **No invention**: worker may only state what it read or ran in the worktree; unknowns are marked `UNVERIFIED`. Reviewer greps every API/config/field the diff introduces and rejects anything that doesn't exist in the repo or installed deps.
- **Comments**: only non-obvious invariants and workarounds, one line. Narrative comments, change logs, commented-out code and TODOs without a key are rejected.

## Daily use

```
forge discover decisions.md --project trainer   # new project: questions, then backlog
forge backlog approve trainer       # issues created, tickets written, CLAUDE.md per repo
forge refine 41                     # fetches issue via gh, checks readiness, lists questions
forge refine post 41                # optional: put reporter questions on the issue
forge refine accept 41              # READY; planning now allowed
forge plan 41                       # -> ~/.forge/plans/41/plan.md  (read it)
forge plan revise 41 "…"            # optional: re-plan with your feedback, or edit plan.json directly
forge plan approve 41               # creates tasks; workers may now start
forge plan list                     # all plans and status
forge loop --every 120              # leave running in a tmux pane (or cron: */5 * * * * forge run)
forge status                        # one line per task
forge tui                           # the same tasks full-screen, live and read-only; ? lists the keys
forge review --open                 # next item for you; opens diff + summary + findings in VS Code
forge approve <id> -m "msg" --pr    # YOUR commit, pushed, PR opened via gh if present
forge reject <id> --tag defect "why"   # back to the worker; tags: defect|spec|style|env
forge next 42                       # refine → answers → plan, stops at plan approve
forge approve <id> --merge          # commit, push, PR, squash-merge, pull main
forge approve <id> --pr | --merge    # a task approved earlier without a PR (or whose push, PR or merge failed): push again if needed, open the PR, merge
forge approve <id> --merged         # you merged it outside forge: releases the tasks waiting on it
forge ticket close 42               # all subtasks approved and merged → test main in every repo of the ticket → close issue
forge clean --done                  # drop worktrees of approved tasks
forge status --digest               # posts the Slack digest (hourly cron for a "standup")
forge finance report --post         # weekly cron: spend + run-cost report
```

`forge add "goal" --key 41 --accept "pytest tests/x.py passes"` skips the planner for a one-liner task.

## Layout

```
forge.json            config
bin/forge             the CLI (python3, stdlib only)
forge/tui.py          the dashboard (forge tui; curses, stdlib only); docs/tui-design.md is its spec
bin/guard.py          PreToolUse hook that keeps agents off git
prompts/              refiner planner worker tech-lead + discover-{product,architect,qa,finance,challenger}.md
finance/ledger.jsonl  every agent run: role, model, tokens, notional cost
templates/            generated hook settings (install.sh)
tickets/              your inputs
tasks/<id>/           spec.json state.json worker.log patch.diff summary.md review.json
~/.forge/plans/KEY/   refine.{json,md}  plan.json (source of truth) + plan.md   ← outside every repo
~/.forge/plans/_discovery/NAME/   questions.md backlog.md + per-role JSON + CLAUDE.<repo>.md
.worktrees/<id>/      one git worktree per task (branch feat/<key>-<subtask>)
```

Run the tests with `python3 -m unittest discover -s tests` (stdlib only, no install).

## Two setups from one checkout

- **Personal / GitHub** (default config): `tracker.kind: github`, `repos: {"server": "~/projects/trainer-server", "android": "~/projects/trainer-android"}`, `require_refine: true`. Start with `forge discover`.
- **Work / Jira**: `tracker.kind: jira`, single `repo`, `branch_prefix` as the team uses. Tickets already exist, so skip discover.

One forge folder per project, each with its own `plans_dir`. `forge init` regenerates the machine-specific bits (hook settings, directories).

## Limits to know

- A Max seat's rate limit is shared by all workers. 3 concurrent is comfortable; 5+ will stall under load.
- Agents can read what is in their worktree, seeded files included, so keep secrets out of it. With `"isolation": "off"`, agents' commands and the tests have your own file and network access.
- `forge approve` commits only the diff you were shown, so read it for anything above low risk. Ignored files are neither shown nor committed.
- The reviewer catches spec drift and weakened tests; it does not replace your judgement on design.

## Which repo a ticket is planned in

The planner's questions are cleaned when the plan is read: a plain string is a question to the tech lead, and a question with no usable number (or a repeated one) gets the next free number, which plan.md shows as `N. [to] question` for `forge plan answer KEY N`. An entry with no question text, or questions that are not a list, move to `_ignored_questions` in plan.json, never deleted, and are counted in a note; `forge plan approve` then stops until you revise the plan (`forge plan revise KEY "..."`) or pass `--force`.

The planner runs in the repo named by a `repo: <name>` line in the issue body (a name from `repos` in forge.json), or by `forge plan KEY --repo <name>`. With more than one repo mapped and neither given, `forge plan` refuses rather than guessing, because a plan generated in the wrong repo queues workers against the wrong codebase and the wrong test command. `forge status` shows the repo per task; check that column before `forge plan approve`. If a plan was approved against the wrong repo and no worker has started, `forge plan withdraw KEY` removes the queued tasks and returns the plan to draft so it can be regenerated.

Note on GitHub: `gh issue view N --comments` prints only the comments when its output is not a terminal. Forge fetches the title and body in a second call and joins them, so the refiner, tech lead and planner see the whole issue.

## Owner steps run like worker steps

An owner subtask (device run, paid-vendor live test, anything needing a secret or a hand) carries `owner_run` in the plan: preflight checks, the commands in order, prompts for physical actions, the JUnit XML that counts as evidence, and one check per acceptance criterion naming the test classes that must pass, must not run, or may fail. An owner step has no forge commit, so tasks that depend on it start as soon as it is approved. If its code is in your own PR, name the PR when you mark the step done: `forge approve <id> --pr-url https://github.com/OWNER/REPO/pull/N` (accepted only for a step still waiting for you; refused when GitHub does not answer, the link is not a pull request, or the PR was closed unmerged). The dependents then wait until GitHub says it is merged, `forge status` names the PR, and `forge ticket close` checks it and tests the repo like any other PR. `forge owner run <id>` runs that script the way the loop runs a worker, streams and logs the output, reads the XML rather than the exit code, writes `tasks/<id>/owner-run.md` and `evidence/`, posts the per-criterion result on the issue, and approves the step on green. On red it names the failure shape it recognises (no device, zero tests ran, cleartext blocked, no TCP path, version skew, dependency conflict, Room schema assets) and, for code defects, prints the exact `forge plan extend` with `--defect-in` and offers to run it. After every device test step and at the end it captures the device log and `dumpsys media_session` into `evidence/`, and the report says who the system delivered each media button to, which packages hold a MediaSession and which holds the button, and which instrumented tests started, finished or aborted; the diagnosis distinguishes "the app has no session" (service not alive) from "the app's session loses the button" (inactive, not PLAYING, or out-played). `forge plan extend KEY "..." --evidence FILE` (repeatable) attaches a filtered excerpt of a log or dump to the defect so the planner reads the facts, not a paraphrase. `forge doctor` runs the same preflight on demand with a fix per failure.

## Audit log in the repo

`forge ticket close KEY` renders `docs/forge/KEY/audit.md` into the code repo: refinement rounds and questions, plan and post-merge extensions, every subtask with its models, rounds, verdicts, owner rejects and tags, false accepts, PR, owner-run results, and the notional spend. `plan.json` and the owner-run summaries sit beside it. Before anything is committed or pushed, close prints each file and the closing comment (hidden characters, HTML comments and unrendered Markdown made visible) and asks `merge ...? [y/N]`. Only `y` goes on: forge commits as you on `forge/KEY-audit`, opens the PR, squash-merges, and lists it in the closing comment. Anything else, Ctrl-C included, removes the files, publishes nothing and leaves the issue open; run close again to be asked again (if an audit is already committed on the base branch, the next close uses that one and shows no files, and forge says so). No close posts its comment without a yes: when there are no files to show (audit off, already committed, or unchanged) it asks `post this comment and close KEY? [y/N]`. If the commit fails after your yes, close stops and the issue stays open. **The ticket is marked closed (`tickets/KEY.closed`, which `forge status` and the TUI read) only after the tracker accepted the close.** If it refused (an HTTP error, a timeout), close stops, says the ticket is not marked closed and names the retry; the refusal may still have gone through, so check the issue first. A retry does not repeat what worked: on a Jira-style tracker the closing comment is posted once (`tickets/KEY.closing.json` remembers it, and the audit PR link, until the close completes), and the audit already on the base branch is reused. The tests run again. If the tracker keeps refusing the move to its `done` state (a workflow that does not allow Done from where the ticket is), move it by hand and close again: forge asks whether it is already Done and, on `y`, marks it closed. Redaction and credential scrubbing apply: private-key blocks, known token formats (GitHub, GitLab, npm, Anthropic, OpenAI, Stripe, AWS, Google, Slack, Atlassian, Supabase, JWT), passwords in URLs, bearer values, `key=value` secrets and long random-looking strings are masked. The closing comment is masked the same way. Links and images in the `.md` files are published as plain text, with URLs written `https[:]//`; code stays as written where it is certainly code (a fenced block starting at the beginning of a line, or inline code closed on its own line, outside tables). The scrub is pattern-based and can miss a secret, which is why you read the files first. `"audit": false` in forge.json turns it off. When an acceptance criterion is withdrawn after the fact (an owner step that can no longer pass because the product decision changed), `forge ticket close KEY --superseded-by NEW --reason "..."` withdraws the open owner steps, records the reason and the new issue in the audit and the closing comment, and closes (if you say no, or close fails before your yes, nothing is withdrawn, so run it again with the flags, corrected if need be); worker subtasks must still be approved.

Beside the audit, close also writes `docs/forge/KEY/tutorial.md`: the ticket explained so a 5-year-old could follow it (the problem, what changed, how the design fits together, how the tests prove it, with everyday comparisons), then a short "For grown-ups" list naming the real files and ideas. One model call writes it from the audit, `plan.json` and each merged PR's diff (subtask branches are gone by then), using only facts from those inputs and marking guesses as guesses; the prompt is `prompts/tutorial.md`. It ships in the same `forge/KEY-audit` PR, so it never shows in `forge review`. The model runs with no tools and no MCP servers. It never blocks the close: if the model fails or times out, the audit publishes without it and the reason is in `logs/tutorial-KEY-*.log`. `models.tutorial` in forge.json picks the model (default `sonnet`, on forge's own login like every agent); `"tutorial": false` turns it off, and `"audit": false` turns off both. `forge tutorial KEY` regenerates one ticket's tutorial on demand, shows it, asks the same `[y/N]` and publishes it on its own `forge/KEY-tutorial` PR, for tickets closed before tutorials existed or one you want redone; it runs even when those switches are off.

## License

MIT. See [LICENSE](LICENSE). Contributions are accepted under the same license.
