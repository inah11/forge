"""A task committed with `forge approve` and no PR can be published later (issue 100).

Approve commits, and pushes when it can, but opens a PR and merges only with --pr or --merge. A task approved without them, or one
whose push, `gh pr create` or merge failed, was `approved` with no forge command left that moved it on, and the tasks that depend on
it waited for a merge nobody could ask forge for. `forge approve ID --pr` and `--merge` now work on such a task, after checking the
branch still holds exactly what you reviewed.

A real local git origin; `gh` is faked.
"""
import contextlib
import io
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from test_attack_approve import ApproveCase
from test_attack_escape import git

from test_attack_tui import task as tui_task
from test_dependencies import DependencyCase

PR = "https://github.com/you/app/pull/9"
ID = "7--api"


class PublishCase(DependencyCase):
    def setUp(self):
        super().setUp()
        f = self.forge
        self.gh = []   # every gh command forge ran
        self.have_gh = True
        self.created = PR
        real_sh = f.sh

        def fake_sh(cmd, cwd=None, check=True, capture=True, env=None):
            line = cmd if isinstance(cmd, str) else " ".join(cmd)
            if "gh pr view" in line:
                self.pr_views.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout=self.pr_state + "\n", stderr="")
            if "gh " in line:
                self.gh.append(line)
                if "gh pr merge" in line: self.pr_state = "MERGED"
                return subprocess.CompletedProcess(cmd, 0, stdout=self.created + "\n" if "gh pr create" in line else "", stderr="")
            return real_sh(cmd, cwd, check, capture, env)
        real_which = f.shutil.which
        for p in (mock.patch.object(f, "sh", fake_sh),
                  mock.patch.object(f.shutil, "which", lambda name, *a, **k: ("/usr/bin/gh" if self.have_gh else None) if name == "gh" else real_which(name, *a, **k))):
            p.start(); self.addCleanup(p.stop)

    def committed(self, pushed=False, **extra):
        """The task as the first approve leaves it: one commit on its branch, on the head the reviewer saw."""
        wt = self.tmp / ".worktrees" / ID
        self.git("worktree", "add", "-q", "-b", "feat/7-api", str(wt), "main")
        (wt / "api.txt").write_text("api\n")
        self.git("add", ".", cwd=wt); self.git("commit", "-q", "-m", "#7 api: the api work", cwd=wt)
        if pushed: self.git("push", "-q", "-u", "origin", "feat/7-api", cwd=wt)
        reviewed = {"head": self.git("rev-parse", "main").strip(), "ref": "refs/heads/feat/7-api", "tree": self.git("rev-parse", "feat/7-api^{tree}").strip()}
        self.wt = wt
        return self.task("7", "api", "approved", branch="feat/7-api", worktree=str(wt), repo_path=str(self.repo), reviewed=reviewed,
                         committed="2026-12-30T10:00:00Z", pr_url=None, merged=False, **extra)

    def approve(self, *args):
        """Returns (what was printed, what approve stopped with or None)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try: self.forge.cmd_approve([ID, *args])
            except SystemExit as e: return out.getvalue(), str(e) + out.getvalue()
        return out.getvalue(), None

    def state(self): return self.forge.load(ID, "state.json")

    def on_origin(self):
        return "feat/7-api" in self.git("ls-remote", "--heads", "origin")

    def calls(self, word): return [l for l in self.gh if word in l]


class PublishACommittedTaskTest(PublishCase):
    def test_merge_pushes_opens_the_pr_merges_it_and_the_dependent_task_starts(self):
        self.committed(); self.task("7", "web", "queued", ["api"])
        self.tick(); self.assertEqual(self.started, [])
        out, stopped = self.approve("--merge")
        self.assertIsNone(stopped, out)
        self.assertEqual(len(self.calls("gh pr create")), 1); self.assertEqual(len(self.calls("gh pr merge")), 1)   # a PR needs the branch pushed
        self.assertFalse(self.on_origin())   # and a merged one's remote branch is deleted, as at the first approve
        self.assertEqual((self.state()["pr_url"], self.state()["merged"]), (PR, True))
        self.tick(); self.assertEqual(self.started, ["7--web"])

    def test_the_pr_is_titled_and_described_from_the_commit(self):
        self.committed()
        self.approve("--pr")
        create = self.calls("gh pr create")
        self.assertTrue(create and "#7 api: the api work" in create[0], create)

    def test_the_ticket_gets_the_pr_link(self):
        self.committed()
        self.approve("--pr")
        said = self.calls("gh issue comment")
        self.assertTrue(said and PR in said[0], said)

    def test_pr_alone_opens_it_and_does_not_merge(self):
        self.committed(); self.task("7", "web", "queued", ["api"])
        out, stopped = self.approve("--pr")
        self.assertIsNone(stopped, out)
        self.assertEqual(self.calls("gh pr merge"), []); self.assertEqual((self.state()["pr_url"], self.state()["merged"]), (PR, False))
        self.tick(); self.assertEqual(self.started, [])   # waits for the merge
        out, stopped = self.approve("--pr")               # a second --pr: there is a PR
        self.assertIsNotNone(stopped); self.assertIn(PR, stopped); self.assertEqual(len(self.calls("gh pr create")), 1)

    def test_a_branch_already_on_origin_is_published_too(self):
        self.committed(pushed=True)
        out, stopped = self.approve("--pr")
        self.assertIsNone(stopped, out); self.assertEqual(self.state()["pr_url"], PR)

    def test_it_works_after_forge_clean_removed_the_worktree(self):
        self.committed()
        self.git("worktree", "remove", "--force", str(self.wt))
        out, stopped = self.approve("--pr")
        self.assertIsNone(stopped, out); self.assertTrue(self.on_origin()); self.assertEqual(self.state()["pr_url"], PR)


    def test_a_push_that_fails_stops_it_and_changes_nothing(self):
        self.committed()
        self.git("remote", "set-url", "origin", str(self.tmp / "gone.git"))
        out, stopped = self.approve("--pr")
        self.assertIsNotNone(stopped, out); self.assertIn("push failed", stopped)
        self.assertEqual(self.gh, []); self.assertEqual((self.state()["pr_url"], self.state()["merged"]), (None, False))


class ATaskThatAlreadyHasAPrTest(PublishCase):
    def test_merge_merges_the_open_pr_and_opens_no_second(self):
        self.committed(pushed=True); self.forge.set_state(ID, "approved", pr_url=PR)
        out, stopped = self.approve("--merge")
        self.assertIsNone(stopped, out)
        self.assertEqual(self.calls("gh pr create"), []); self.assertEqual(len(self.calls("gh pr merge")), 1); self.assertTrue(self.state()["merged"])

    def test_a_pr_merged_on_github_is_recorded_without_merging_again(self):
        self.committed(pushed=True); self.forge.set_state(ID, "approved", pr_url=PR); self.pr_state = "MERGED"
        out, stopped = self.approve("--merge")
        self.assertIsNone(stopped, out); self.assertEqual(self.calls("gh pr merge"), []); self.assertTrue(self.state()["merged"])

    def test_a_closed_pr_and_no_answer_from_github_are_refused(self):
        self.committed(pushed=True); self.forge.set_state(ID, "approved", pr_url=PR)
        for said in ("CLOSED", ""):
            with self.subTest(said=said):
                self.pr_state = said
                out, stopped = self.approve("--merge")
                self.assertIsNotNone(stopped, out); self.assertEqual(self.calls("gh pr merge"), []); self.assertFalse(self.state()["merged"])


class RefusalsTest(PublishCase):
    def refused(self, *args):
        out, stopped = self.approve(*args)
        self.assertIsNotNone(stopped, f"approve went ahead: {out}")
        self.assertEqual(self.gh, []); self.assertFalse(self.on_origin()); self.assertEqual(self.state()["pr_url"], None); self.assertFalse(self.state()["merged"])
        return stopped

    def test_a_commit_planted_on_the_branch_after_approve_is_not_pushed(self):
        self.committed()
        (self.wt / "planted.txt").write_text("x\n"); self.git("add", ".", cwd=self.wt); self.git("commit", "-q", "-m", "planted", cwd=self.wt)
        self.assertIn("reviewed", self.refused("--merge"))

    def test_an_amended_commit_is_not_pushed(self):
        self.committed()
        (self.wt / "api.txt").write_text("changed after review\n"); self.git("add", ".", cwd=self.wt); self.git("commit", "-q", "--amend", "--no-edit", cwd=self.wt)
        self.assertIn("reviewed", self.refused("--pr"))

    def test_an_empty_commit_on_top_is_not_pushed_either(self):
        self.committed()
        self.git("commit", "-q", "--allow-empty", "-m", "extra", cwd=self.wt)
        self.assertIn("reviewed", self.refused("--pr"))

    def test_a_merged_task_is_refused(self):
        self.committed(); self.forge.set_state(ID, "approved", merged=True)
        out, stopped = self.approve("--merge")
        self.assertIsNotNone(stopped); self.assertIn("merged", stopped); self.assertEqual(self.gh, [])

    def test_a_commit_message_is_refused_because_the_commit_is_made(self):
        self.committed()
        self.assertIn("-m", self.refused("--pr", "-m", "other"))

    def test_without_gh_it_says_so_and_pushes_nothing(self):
        self.committed(); self.have_gh = False
        self.assertIn("gh", self.refused("--pr"))

    def test_a_task_that_is_not_approved_still_goes_the_first_approve_way(self):
        self.task("7", "api", "queued")
        out, stopped = self.approve("--merge")
        self.assertIn("not awaiting approval", stopped)


class GhMissingAtTheFirstApproveTest(PublishCase):
    def test_it_says_no_pr_was_opened_instead_of_saying_nothing(self):
        self.committed(); self.have_gh = False
        st = self.state(); st["state"] = "needs_human"
        text, pushed, pr_url, merged = self.forge.publish(self.c, ID, st, self.wt, "s", "b", ["--pr"])
        self.assertTrue(pushed); self.assertIsNone(pr_url)
        self.assertIn("gh not found", text); self.assertIn("no PR opened", text)


class TheFirstApproveStillPublishesTest(ApproveCase):
    def test_pr_pushes_and_opens_the_pr_at_the_first_approve(self):
        f, gh = self.forge, []
        bare = Path(tempfile.mkdtemp()) / "origin.git"; self.addCleanup(shutil.rmtree, bare.parent, True)
        git(self.worktree, "init", "-q", "--bare", "-b", "main", str(bare)); git(self.worktree, "remote", "add", "origin", str(bare))
        real_sh = f.sh

        def fake_sh(cmd, cwd=None, check=True, capture=True, env=None):
            line = cmd if isinstance(cmd, str) else " ".join(cmd)
            if "gh " in line:
                gh.append(line); return subprocess.CompletedProcess(cmd, 0, stdout=PR + "\n", stderr="")
            return real_sh(cmd, cwd, check, capture, env)
        self.round()
        with mock.patch.object(f, "sh", fake_sh), mock.patch.object(f.shutil, "which", lambda n, *a, **k: "/usr/bin/gh" if n == "gh" else shutil.which(n, *a, **k)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            f.cmd_approve([self.tid, "-m", "m", "--pr"])
        self.assertTrue([l for l in gh if "gh pr create" in l], gh)
        self.assertEqual((self.state()["state"], self.state()["pr_url"]), ("approved", PR))
        self.assertIn("feat/7", git(self.worktree, "ls-remote", "--heads", "origin"))


class ForgeSaysWhatToDoTest(PublishCase):
    def test_the_status_note_names_the_command(self):
        self.committed()
        tasks = {t: (s, st) for t, s, st in self.forge.all_tasks()}
        note = self.forge.status_note(ID, *tasks[ID], tasks, self.c)
        self.assertIn(f"forge approve {ID} --pr | --merge", note)

    def test_with_a_pr_the_note_stays_pr_open(self):
        self.committed(); self.forge.set_state(ID, "approved", pr_url=PR)
        tasks = {t: (s, st) for t, s, st in self.forge.all_tasks()}
        self.assertEqual(self.forge.status_note(ID, *tasks[ID], tasks, self.c), "PR open")

    def test_the_next_line_names_it_when_a_task_waits_for_the_merge(self):
        self.committed(); self.task("7", "web", "queued", ["api"])
        nxt = self.forge.next_step(self.c, list(self.forge.all_tasks()))
        self.assertIn(f"forge approve {ID} --merge", nxt)
        self.assertNotIn("--merged", nxt.split(f"forge approve {ID} --merge")[0])   # the by-hand command is not what it leads with

    def test_the_tui_names_it_too(self):
        tui = self.forge.load_tui()
        snap = {"time": "10:00", "version": "0", "spend": 0, "loop": True, "loop_cmd": "forge loop", "closed": [], "error": "",
                "tasks": [tui_task(ID, "approved", pr="", merged=False, publishable=True), tui_task("7--web", "queued", after=[(ID, "not merged")])]}
        step = tui.next_step(snap)
        self.assertIn(f"forge approve {ID} --merge", step["cmd"]); self.assertNotIn("gh pr view", step["cmd"])

    def test_the_review_prompt_does_not_say_commit_only(self):
        said = []
        with mock.patch("builtins.input", lambda p="": said.append(p) or "q"):
            self.forge.review_prompt(ID, mock.Mock(), [])
        self.assertTrue(said and "commit only" not in said[0], said)
        self.assertNotIn("commit only", self.forge.HELP["review"])


class ATaskApprovedBeforeForgeRecordedWhatYouReviewedTest(PublishCase):
    """Tasks approved before issue 13 have no `reviewed` record, so the branch cannot be checked: forge must not point at a command that refuses."""
    def old(self):
        self.committed(); st = self.state(); st.pop("reviewed"); self.forge.save(ID, "state.json", st)

    def test_the_refusal_says_there_is_no_record_not_that_the_branch_changed(self):
        self.old()
        out, stopped = self.approve("--merge")
        self.assertIsNotNone(stopped); self.assertEqual(self.gh, []); self.assertFalse(self.on_origin())
        self.assertIn("before forge recorded", stopped); self.assertIn("--merged", stopped); self.assertNotIn("different change", stopped)

    def test_the_status_note_does_not_offer_the_command_that_refuses(self):
        self.old()
        tasks = {t: (s, st) for t, s, st in self.forge.all_tasks()}
        note = self.forge.status_note(ID, *tasks[ID], tasks, self.c)
        self.assertNotIn("--pr | --merge", note); self.assertIn("--merged", note)

    def test_the_next_line_does_not_offer_it_either(self):
        self.old(); self.task("7", "web", "queued", ["api"])
        nxt = self.forge.next_step(self.c, list(self.forge.all_tasks()))
        self.assertNotIn(f"forge approve {ID} --merge ", nxt); self.assertIn("--merged", nxt)

    def test_the_tui_does_not_offer_it_either(self):
        tui = self.forge.load_tui()
        snap = {"time": "10:00", "version": "0", "spend": 0, "loop": True, "loop_cmd": "forge loop", "closed": [], "error": "",
                "tasks": [tui_task(ID, "approved", pr="", merged=False, publishable=False), tui_task("7--web", "queued", after=[(ID, "not merged")])]}
        self.assertNotIn(f"forge approve {ID} --merge", tui.next_step(snap)["cmd"])

    def test_the_tui_snapshot_says_whether_it_can_be_published(self):
        self.committed()
        snap = {t["id"]: t for t in self.forge.dashboard_data(self.c)["tasks"]}
        self.assertTrue(snap and snap[ID]["publishable"])
        st = self.state(); st.pop("reviewed"); self.forge.save(ID, "state.json", st)
        self.assertFalse({t["id"]: t for t in self.forge.dashboard_data(self.c)["tasks"]}[ID]["publishable"])
