"""A task starts only when the work it depends on is in the branch workers start from (issue 43): approved is not merged.
A real local git origin; `gh` and the worker are faked."""
import contextlib
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_attack_refiner import load_forge

PR = "https://github.com/you/app/pull/9"


class Reached(Exception):
    """Raised by the fake of the call that launches a worker."""


class DependencyCase(unittest.TestCase):
    def setUp(self):
        self.forge = f = load_forge()
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.origin, self.repo = self.tmp / "origin.git", self.tmp / "app"
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=self.tmp)
        self.git("clone", "-q", str(self.origin), str(self.repo), cwd=self.tmp)
        for k, v in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            self.git("config", k, v)
        (self.repo / "a.txt").write_text("start\n")
        self.git("checkout", "-q", "-B", "main"); self.git("add", "."); self.git("commit", "-q", "-m", "start"); self.git("push", "-q", "-u", "origin", "main")
        f.ROOT = self.tmp; f.TASKS = self.tmp / "tasks"; f.LOGS = self.tmp / "logs"; f.WT_ROOT = self.tmp / ".worktrees"
        (self.tmp / "logs").mkdir()
        self.c = {"repo": str(self.repo), "base_branch": "main", "branch_prefix": "feat/", "max_workers": 3, "worker_timeout_min": 40,
                  "test_cmd": "true", "models": {}, "plans_dir": str(self.tmp / "plans"), "allowed_bash": [], "worker_max_turns": 1,
                  "claude_home": str(self.tmp / "account"), "tracker": {"kind": "github", "repo": "you/app"}}
        self.pr_state = "OPEN"; self.pr_views = []; self.on_pr_view = lambda: None
        real_sh = f.sh
        self.started = []
        self.real_start = f.start_worker

        def fake_sh(cmd, cwd=None, check=True, capture=True, env=None):
            if "gh pr view" in (cmd if isinstance(cmd, str) else " ".join(cmd)):
                self.pr_views.append(cmd); self.on_pr_view()
                return subprocess.CompletedProcess(cmd, 0, stdout=self.pr_state + "\n", stderr="")
            return real_sh(cmd, cwd, check, capture, env)
        for p in (mock.patch.object(f, "cfg", lambda: self.c), mock.patch.object(f, "sh", fake_sh),
                  mock.patch.object(f, "start_worker", lambda c, tid, spec, st: self.started.append(tid))):
            p.start(); self.addCleanup(p.stop)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, check=True, capture_output=True, text=True).stdout

    def task(self, key, sub, state, depends=(), owner=False, **extra):
        tid = f"{key}--{sub}"
        self.forge.save(tid, "spec.json", {"id": sub, "ticket": key, "jira": key, "goal": sub, "repo": None, "owner": owner, "depends_on": list(depends)})
        self.forge.set_state(tid, state, rounds=0, **extra)
        return tid

    def tick(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.forge.tick(self.c)
        return out.getvalue()

    def status(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.forge.cmd_status([])
        return out.getvalue()

    def merged_flag(self, tid):
        return self.forge.load(tid, "state.json").get("merged")


class WaitForTheMergeTest(DependencyCase):
    def test_an_open_pr_holds_the_dependent_back_until_it_is_merged(self):
        self.task("7", "api", "approved", pr_url=PR, merged=False)
        self.task("7", "web", "queued", ["api"])
        self.tick()
        self.assertEqual(self.started, [])
        out = self.status()
        self.assertIn("PR not merged", out); self.assertIn(PR, out)
        self.pr_state = "MERGED"
        self.tick()
        self.assertEqual(self.started, ["7--web"]); self.assertTrue(self.merged_flag("7--api"))

    def test_a_plain_approve_waits_until_the_branch_is_in_the_base_branch(self):
        self.git("checkout", "-q", "-b", "feat/7-api"); (self.repo / "api.txt").write_text("api\n")
        self.git("add", "."); self.git("commit", "-q", "-m", "api"); self.git("checkout", "-q", "main")
        self.task("7", "api", "approved", branch="feat/7-api", repo_path=str(self.repo), merged=False)
        self.task("7", "web", "queued", ["api"])
        self.tick()
        self.assertEqual(self.started, [])
        self.git("merge", "-q", "--squash", "feat/7-api"); self.git("commit", "-q", "-m", "api (squashed)"); self.git("push", "-q")
        self.tick()
        self.assertEqual(self.started, ["7--web"])

    def test_a_subtask_of_the_same_name_in_another_ticket_does_not_count(self):
        self.task("41", "api", "approved", merged=True)
        self.task("7", "api", "approved", pr_url=PR, merged=False)
        self.task("7", "web", "queued", ["api"])
        self.tick()
        self.assertEqual(self.started, [])

    def test_a_finished_owner_step_and_a_withdrawn_one_do_not_hold_anything_back(self):
        self.task("7", "device", "approved", owner=True)
        self.task("7", "old", "withdrawn")
        self.task("7", "web", "queued", ["device", "old"])
        self.tick()
        self.assertEqual(self.started, ["7--web"])

    def test_a_task_with_its_worktree_is_not_held_back(self):
        self.task("7", "api", "approved", pr_url=PR, merged=False)
        self.task("7", "web", "queued", ["api"], worktree=str(self.tmp))   # a rework round: it has started
        self.tick()
        self.assertEqual(self.started, ["7--web"])

    def test_approve_merged_marks_it_by_hand_and_only_for_an_approved_task(self):
        self.task("7", "api", "approved", merged=False)
        self.task("7", "web", "queued", ["api"])
        self.tick()
        self.assertEqual(self.started, [])
        self.forge.cmd_approve(["7--api", "--merged"])
        self.assertTrue(self.merged_flag("7--api"))
        self.tick()
        self.assertEqual(self.started, ["7--web"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.forge.cmd_approve(["7--web", "--merged"])

    def test_approve_merged_is_refused_unless_github_says_the_pr_is_no_longer_open(self):
        self.task("7", "api", "approved", pr_url=PR, merged=False)
        for self.pr_state in ("OPEN", ""):   # "": GitHub did not answer
            with self.subTest(self.pr_state), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.forge.cmd_approve(["7--api", "--merged"])
            self.assertFalse(self.merged_flag("7--api"))
        self.pr_state = "CLOSED"   # merged some other way, the PR closed unmerged
        with contextlib.redirect_stdout(io.StringIO()):
            self.forge.cmd_approve(["7--api", "--merged"])
        self.assertTrue(self.merged_flag("7--api"))

    def test_a_dependency_whose_repo_folder_is_gone_does_not_stop_the_other_tasks(self):
        self.task("7", "api", "approved", branch="feat/7-api", repo_path=str(self.tmp / "moved"), merged=False)
        self.task("7", "web", "queued", ["api"])
        self.task("8", "other", "queued")
        self.assertIn("7--api", self.tick())
        self.assertEqual(self.started, ["8--other"])
        self.assertEqual(self.forge.load("7--web", "state.json")["state"], "queued")

    def test_a_reject_made_during_the_merge_check_is_kept(self):
        self.task("7", "api", "approved", pr_url=PR, merged=False)
        self.task("7", "web", "queued", ["api"])
        self.pr_state = "MERGED"
        self.on_pr_view = lambda: self.forge.cmd_reject(["7--api", "--tag", "defect", "wrong result"])
        self.tick()
        self.assertEqual(self.forge.load("7--api", "state.json")["state"], "queued")
        self.assertEqual(self.started, [])

    def test_the_merge_check_asks_once_per_pr_and_leaves_the_active_gh_account_alone(self):
        self.c["tracker"]["gh_user"] = "someone"
        self.task("7", "api", "approved", pr_url=PR, merged=False)
        for sub in ("a", "b", "c"): self.task("7", sub, "queued", ["api"])
        self.tick()
        self.assertEqual(len(self.pr_views), 1)
        self.assertNotIn("auth switch", self.pr_views[0]); self.assertIn("gh auth token --user someone", self.pr_views[0])


class CloseNeedsTheMergeTest(DependencyCase):
    """forge ticket close counts a subtask as merged only when its code is in the base branch, with a PR or without (issue 54)."""

    def setUp(self):
        super().setUp()
        f = self.forge; self.c["audit"] = False; self.closed = []
        inner = f.sh; self.real_close_gate = f.close_gate

        def fake_sh(cmd, *a, **k):
            if "gh issue close" in (cmd if isinstance(cmd, str) else " ".join(cmd)):
                self.closed.append(cmd); return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return inner(cmd, *a, **k)
        for p in (mock.patch.object(f, "sh", fake_sh), mock.patch.object(f, "close_gate", lambda *a: ("green", "")),
                  mock.patch("builtins.input", lambda *a: "y")):
            p.start(); self.addCleanup(p.stop)
        self.git("checkout", "-q", "-b", "feat/7-api"); (self.repo / "api.txt").write_text("api\n")
        self.git("add", "."); self.git("commit", "-q", "-m", "api"); self.git("checkout", "-q", "main")
        self.task("7", "api", "approved", branch="feat/7-api", repo_path=str(self.repo), merged=False)

    def close(self):
        """What it printed, and whether it refused."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try: self.forge.ticket_close(self.c, "7")
            except SystemExit as e: return out.getvalue() + str(e), True
        return out.getvalue(), False

    def assert_refused(self):
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("7--api", out); self.assertIn("--merged", out)
        self.assertEqual(self.closed, []); self.assertFalse((self.tmp / "tickets" / "7.closed").exists())

    def test_a_plain_commit_holds_the_close_back_until_it_is_merged(self):
        self.assert_refused()
        self.git("merge", "-q", "--squash", "feat/7-api"); self.git("commit", "-q", "-m", "api (squashed)"); self.git("push", "-q")
        out, refused = self.close()
        self.assertFalse(refused, out); self.assertEqual(len(self.closed), 1)

    def test_marked_merged_by_hand_it_closes_and_owner_and_withdrawn_steps_do_not_hold_it_back(self):
        self.task("7", "device", "approved", owner=True)
        self.task("7", "old", "withdrawn", owner=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.forge.cmd_approve(["7--api", "--merged"])
        out, refused = self.close()
        self.assertFalse(refused, out); self.assertEqual(len(self.closed), 1)

    def test_a_repo_folder_that_is_gone_refuses_instead_of_crashing(self):
        self.forge.set_state("7--api", "approved", repo_path=str(self.tmp / "moved"))
        self.assert_refused()


    def rework(self):
        """A second commit on the branch, as after reject, rework and approve again."""
        self.git("checkout", "-q", "feat/7-api"); (self.repo / "api.txt").write_text("api\nreworked\n")
        self.git("commit", "-q", "-a", "-m", "rework"); self.git("checkout", "-q", "main")

    def squash(self, ref="feat/7-api"):
        self.git("merge", "-q", "--squash", ref); self.git("commit", "-q", "-m", "squashed"); self.git("push", "-q")

    def test_a_branch_of_two_commits_squashed_into_one_counts_as_merged(self):
        self.rework(); self.squash()
        self.task("7", "web", "queued", ["api"]); self.tick()
        self.assertEqual(self.started, ["7--web"])
        self.forge.set_state("7--web", "withdrawn")
        out, refused = self.close()
        self.assertFalse(refused, out); self.assertEqual(len(self.closed), 1)

    def test_a_branch_merged_only_in_part_is_refused(self):
        self.rework(); self.squash("feat/7-api~1")
        self.assert_refused()

    def test_a_github_that_does_not_answer_is_not_reported_as_not_merged(self):
        self.forge.set_state("7--api", "approved", pr_url=PR); self.pr_state = ""
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("could not check", out); self.assertNotIn("not merged into", out)
        self.assertEqual(self.closed, [])

    def test_an_origin_that_cannot_be_read_is_not_reported_as_not_merged(self):
        self.git("remote", "set-url", "origin", str(self.tmp / "gone.git"))
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("could not check", out); self.assertNotIn("not merged into", out)
        self.assertEqual(self.closed, [])


    def push_from_elsewhere(self):
        """The api work squash-merged on GitHub: it reaches origin, not your checkout."""
        other = self.tmp / "other"
        self.git("clone", "-q", str(self.origin), str(other), cwd=self.tmp)
        (other / "api.txt").write_text("api\n")
        self.git("add", ".", cwd=other)
        self.git("-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "api (squashed)", cwd=other)
        self.git("push", "-q", cwd=other)

    def close_tested(self):
        """close() with the real test-run checkout: also the .txt files each test run saw."""
        tested = []
        with mock.patch.object(self.forge, "close_gate", self.real_close_gate), \
                mock.patch.object(self.forge, "run_gate", lambda cmd, wt: (tested.append(sorted(p.name for p in Path(wt).glob("*.txt"))), ("green", ""))[1]):
            out, refused = self.close()
        return out, refused, tested

    def test_the_tests_run_on_origins_copy_when_the_local_base_branch_cannot_be_updated(self):
        self.push_from_elsewhere()
        (self.repo / "api.txt").write_text("untracked, in the way of the pull\n")
        out, refused, tested = self.close_tested()
        self.assertFalse(refused, out)
        self.assertEqual(tested, [["a.txt", "api.txt"]])

    def test_work_merged_only_into_your_local_base_branch_is_refused(self):
        self.git("merge", "-q", "--squash", "feat/7-api"); self.git("commit", "-q", "-m", "api (squashed, not pushed)")
        with contextlib.redirect_stdout(io.StringIO()):
            self.forge.cmd_approve(["7--api", "--merged"])
        out, refused, tested = self.close_tested()
        self.assertTrue(refused, out); self.assertEqual(tested, []); self.assertEqual(self.closed, [])
        self.assertIn("1 commit", out); self.assertIn("not on origin", out); self.assertIn("git push origin main", out)
        self.assertNotIn("diverged", out)

    def test_a_diverged_local_base_branch_is_refused_without_advising_a_push(self):
        self.push_from_elsewhere()
        (self.repo / "mine.txt").write_text("unpushed\n"); self.git("add", "."); self.git("commit", "-q", "-m", "mine")
        self.forge.set_state("7--api", "approved", merged=True)
        out, refused, tested = self.close_tested()
        self.assertTrue(refused, out); self.assertEqual(tested, []); self.assertEqual(self.closed, [])
        self.assertIn("diverged", out); self.assertIn("git log origin/main..main", out); self.assertNotIn("git push", out)

    def test_a_clone_whose_fetch_settings_leave_out_the_base_branch_still_tests_origins_copy(self):
        self.git("config", "remote.origin.fetch", "+refs/heads/other:refs/remotes/origin/other")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.push_from_elsewhere()
        out, refused, tested = self.close_tested()
        self.assertFalse(refused, out)
        self.assertEqual(tested, [["a.txt", "api.txt"]])

    def test_a_red_run_names_the_branch_it_tested(self):
        self.forge.set_state("7--api", "approved", merged=True)
        with mock.patch.object(self.forge, "close_gate", lambda *a: ("red", "boom")):
            out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("origin/main is red", out)

    def test_an_origin_that_cannot_be_read_stops_the_close_even_for_work_already_marked_merged(self):
        self.forge.set_state("7--api", "approved", merged=True)
        self.git("remote", "set-url", "origin", str(self.tmp / "gone.git"))
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("git fetch", out); self.assertIn("forge ticket close 7", out)
        self.assertEqual(self.closed, [])

    def test_a_repo_with_no_origin_still_closes(self):
        self.git("merge", "-q", "--squash", "feat/7-api"); self.git("commit", "-q", "-m", "api (squashed)")
        self.git("remote", "remove", "origin")
        out, refused = self.close()
        self.assertFalse(refused, out); self.assertEqual(len(self.closed), 1)


class NextStepTest(DependencyCase):
    def next(self):
        return self.forge.next_step(self.c, list(self.forge.all_tasks()))

    def test_it_says_what_to_merge_before_a_ticket_can_close(self):
        self.task("7", "api", "approved", branch="feat/7-api", merged=False)
        self.task("7", "device", "approved", owner=True)
        out = self.next()
        self.assertIn("merge", out); self.assertIn("feat/7-api", out); self.assertNotIn("7--device", out)
        self.forge.set_state("7--api", "approved", merged=True)
        self.assertIn("ticket 7 complete", self.next())

    def test_it_names_the_pr_not_another_tickets_owner_step(self):
        self.task("41", "device", "owner", owner=True)
        self.task("7", "device", "approved", owner=True)
        self.task("7", "api", "approved", pr_url=PR, merged=False)
        self.task("7", "web", "queued", ["device", "api"])
        self.assertIn(PR, self.next())

    def test_it_names_the_owner_step_that_blocks(self):
        self.task("41", "device", "owner", owner=True)
        self.task("7", "signing", "owner", owner=True)
        self.task("7", "web", "queued", ["signing"])
        self.assertIn("7--signing", self.next()); self.assertNotIn("41--device", self.next())

    def test_it_counts_only_the_tasks_waiting_on_the_pr_and_names_it_while_others_run(self):
        self.task("7", "api", "approved", pr_url=PR, merged=False)
        self.task("7", "web", "queued", ["api"])
        self.task("8", "x", "reviewing")
        for i in range(4): self.task("8", f"q{i}", "queued", ["x"])
        self.assertIn("1 queued task(s) wait", self.next())
        self.task("9", "r", "running")
        self.assertIn(PR, self.next()); self.assertIn("1 running", self.next())


class FailedFetchTest(DependencyCase):
    def test_a_worktree_is_not_built_on_an_old_copy_when_the_fetch_fails(self):
        self.git("remote", "set-url", "origin", str(self.tmp / "gone.git"))
        f = self.forge
        with mock.patch.object(f, "model_for", lambda *a: "m"), mock.patch.object(f, "claude_cmd", mock.Mock(side_effect=Reached)), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError) as why:
                self.real_start(self.c, "7--web", {"id": "web", "ticket": "7", "jira": "7", "goal": "g", "steps": []}, {"state": "queued"})
        self.assertIn("fetch", str(why.exception))
        self.assertFalse((f.WT_ROOT / "7--web").exists())

    def test_tasks_stay_queued_through_an_outage_and_start_after_it(self):
        f = self.forge
        url = self.git("remote", "get-url", "origin").strip()
        self.task("7", "a", "queued"); self.task("7", "b", "queued")
        state = lambda: [f.load(t, "state.json") for t in ("7--a", "7--b")]
        with mock.patch.object(f, "start_worker", self.real_start), mock.patch.object(f, "claude_cmd", lambda *a, **k: ["true"]):
            self.git("remote", "set-url", "origin", str(self.tmp / "gone.git"))
            self.assertIn("git fetch", self.tick())
            self.assertIn("git fetch", self.status())   # says why nothing starts
            before = [len(st["history"]) for st in state()]
            self.tick()
            self.assertEqual([st["state"] for st in state()], ["queued", "queued"])
            self.assertEqual([len(st["history"]) for st in state()], before)   # a long outage does not grow the file every tick
            self.git("remote", "set-url", "origin", url)
            self.tick()
        self.assertEqual([st["state"] for st in state()], ["running", "running"])
        self.assertFalse(any(st.get("fetch_error") for st in state()))


class OwnerStepPrTest(DependencyCase):
    """An owner step has no forge commit, so its code can sit in the owner's own PR (issue 55). `forge approve <id> --pr-url URL` names it,
    and the tasks that depend on the step then wait for that PR as they do for forge's own."""
    def approve(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try: self.forge.cmd_approve(list(args))
            except SystemExit as e: return out.getvalue() + str(e), True
        return out.getvalue(), False

    def pair(self):
        self.task("7", "device", "owner", owner=True)
        self.task("7", "web", "queued", ["device"])

    def state(self, tid="7--device"):
        return self.forge.load(tid, "state.json")

    def test_a_dependent_waits_for_the_owners_pr_until_it_is_merged(self):
        self.pair()
        out, refused = self.approve("7--device", "--pr-url", PR)
        self.assertFalse(refused, out)
        self.assertEqual((self.state()["state"], self.state().get("pr_url"), self.state().get("merged")), ("approved", PR, False))
        self.tick()
        self.assertEqual(self.started, [])
        status = self.status()
        self.assertIn("PR not merged", status); self.assertIn(PR, status)
        self.pr_state = "MERGED"
        self.tick()
        self.assertEqual(self.started, ["7--web"]); self.assertTrue(self.merged_flag("7--device"))

    def test_without_a_pr_the_dependent_starts_at_once_as_before(self):
        self.pair()
        out, refused = self.approve("7--device")
        self.assertFalse(refused, out)
        self.assertNotIn("pr_url", self.state())
        self.tick()
        self.assertEqual(self.started, ["7--web"])

    def test_a_pr_that_is_already_merged_releases_it_at_once(self):
        self.pair(); self.pr_state = "MERGED"
        out, refused = self.approve("7--device", "--pr-url", PR)
        self.assertFalse(refused, out)
        self.assertTrue(self.merged_flag("7--device"))
        self.tick()
        self.assertEqual(self.started, ["7--web"])

    def test_what_is_not_a_pr_link_is_refused_and_never_reaches_gh(self):
        for bad in ("https://x/a;rm -rf ~/pull/1", "file:///etc/passwd", "https://github.com/you/app/issues/9", "http://github.com/you/app/pull/9",
                    PR + " --force", "$(touch pwned)", "", "-R"):
            with self.subTest(bad):
                self.pair(); out, refused = self.approve("7--device", "--pr-url", bad)
                self.assertTrue(refused, out); self.assertIn("pull/", out)
                self.assertEqual(self.state()["state"], "owner"); self.assertNotIn("pr_url", self.state())
        self.assertEqual(self.pr_views, [])

    def test_a_missing_value_and_mixed_options_are_refused(self):
        self.pair()
        for args in (["7--device", "--pr-url"], ["7--device", "--pr-url", PR, "--merge"], ["7--device", "--pr-url", PR, "--pr"], ["7--device", "--pr-url", PR, "--merged"]):
            with self.subTest(args):
                out, refused = self.approve(*args)
                self.assertTrue(refused, out); self.assertEqual(self.state()["state"], "owner")

    def test_a_step_that_is_not_waiting_for_you_is_refused(self):
        self.task("7", "api", "approved"); self.task("7", "gone", "withdrawn"); self.task("7", "fail", "failed")
        for tid in ("7--api", "7--gone", "7--fail"):
            with self.subTest(tid):
                out, refused = self.approve(tid, "--pr-url", PR)
                self.assertTrue(refused, out); self.assertIn("owner step", out); self.assertNotIn("pr_url", self.state(tid))

    def test_a_github_that_does_not_answer_or_a_pr_closed_unmerged_is_refused(self):
        self.pair()
        for self.pr_state in ("", "CLOSED"):
            with self.subTest(self.pr_state):
                out, refused = self.approve("7--device", "--pr-url", PR)
                self.assertTrue(refused, out); self.assertEqual(self.state()["state"], "owner"); self.assertNotIn("pr_url", self.state())

    def test_the_dashboard_does_not_call_an_owner_step_with_an_open_pr_merged(self):
        (self.tmp / "tickets").mkdir(exist_ok=True)
        self.task("7", "device", "approved", owner=True, pr_url=PR, merged=False); self.task("7", "mic", "approved", owner=True)
        rows = {t["id"]: t for t in self.forge.dashboard_data(self.c)["tasks"]}
        self.assertFalse(rows["7--device"]["merged"])
        self.assertTrue(rows["7--mic"]["merged"])   # no PR: done is done


class CrossRepoDependencyTest(DependencyCase):
    """A worker reads the other mapped repos from your own checkout of them (issue 53). A dependency merged on GitHub is not in that checkout
    until you pull it, so the task waits for the pull and forge says which one. app holds the dependency, web the task that needs it."""
    def setUp(self):
        super().setUp()
        self.web_origin, self.web = self.tmp / "web-origin.git", self.tmp / "web"
        self.git("init", "-q", "--bare", "-b", "main", str(self.web_origin), cwd=self.tmp)
        self.git("clone", "-q", str(self.web_origin), str(self.web), cwd=self.tmp)
        for k, v in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            self.git("config", k, v, cwd=self.web)
        (self.web / "w.txt").write_text("start\n")
        self.git("add", ".", cwd=self.web); self.git("commit", "-q", "-m", "start", cwd=self.web); self.git("push", "-q", "-u", "origin", "main", cwd=self.web)
        self.c["repos"] = {"app": {"path": str(self.repo), "test_cmd": "true"}, "web": {"path": str(self.web), "test_cmd": "true"}}
        # GitHub's side: a second clone of app's origin, where the merge happens
        self.github = self.tmp / "github"
        self.git("clone", "-q", str(self.origin), str(self.github), cwd=self.tmp)
        for k, v in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            self.git("config", k, v, cwd=self.github)

    def merge_on_github(self, name="api.txt"):
        (self.github / name).write_text("api\n")
        self.git("add", ".", cwd=self.github); self.git("commit", "-q", "-m", name, cwd=self.github); self.git("push", "-q", "origin", "main", cwd=self.github)
        return self.git("rev-parse", "HEAD", cwd=self.github).strip()

    def pull_app(self):
        self.git("pull", "-q", "--ff-only", cwd=self.repo)

    def sub(self, sub, repo, state, depends=(), owner=False, **extra):
        tid = f"7--{sub}"
        self.forge.save(tid, "spec.json", {"id": sub, "ticket": "7", "jira": "7", "goal": sub, "repo": repo, "owner": owner, "depends_on": list(depends)})
        self.forge.set_state(tid, state, rounds=0, **extra)
        return tid

    def pair(self, **dep):
        self.sub("api", "app", "approved", merged=True, **dep)
        self.sub("ui", "web", "queued", ["api"])

    def test_a_dependency_merged_but_not_pulled_holds_the_task_back_and_names_the_pull(self):
        self.pair(); self.merge_on_github()
        out = self.tick()
        self.assertEqual(self.started, [])
        self.assertIn(f"git -C {self.repo} pull", out)
        self.assertIn("not pulled", self.status())

    def test_it_starts_once_the_checkout_is_pulled(self):
        self.pair(); self.merge_on_github()
        self.tick(); self.assertEqual(self.started, [])
        self.pull_app()
        self.tick()
        self.assertEqual(self.started, ["7--ui"])

    def test_the_target_does_not_move_while_it_waits(self):
        self.pair(); self.merge_on_github("one.txt")
        self.tick(); self.assertEqual(self.started, [])
        self.pull_app(); self.merge_on_github("two.txt")   # origin moves on; one pull is enough
        self.tick()
        self.assertEqual(self.started, ["7--ui"])

    def test_an_origin_that_cannot_be_read_keeps_it_queued_and_says_why(self):
        self.pair(); self.merge_on_github()
        self.git("remote", "set-url", "origin", str(self.tmp / "gone.git"))
        out = self.tick()
        self.assertEqual(self.started, [])
        self.assertIn("git fetch", out)
        self.assertEqual(self.forge.load("7--ui", "state.json")["state"], "queued")
        self.assertIn("git fetch", self.status())   # the row says why it is not starting

    def test_a_checkout_that_git_cannot_read_keeps_it_waiting(self):
        self.pair(); self.merge_on_github()
        self.tick(); self.pull_app()
        (self.repo / ".git").rename(self.repo / ".git-away")   # a folder that is no longer a repo: git cannot say, which is not "pulled"
        out = self.tick()
        self.assertEqual(self.started, [])
        self.assertIn(f"git -C {self.repo} pull", out)

    def test_a_checkout_folder_that_is_gone_keeps_it_waiting_and_says_so(self):
        self.pair(); self.merge_on_github()
        self.tick(); self.pull_app()
        shutil.rmtree(self.repo)
        self.assertIn(f"git -C {self.repo} pull", self.tick()); self.assertEqual(self.started, [])
        self.forge.save("7--ui", "state.json", {**self.forge.load("7--ui", "state.json"), "pull_for": {}})   # never pinned: the fetch has no folder
        out = self.tick()
        self.assertEqual(self.started, [])
        self.assertIn("is not a folder", out); self.assertIn("not pulled", self.status())

    def test_the_next_step_names_the_pull_also_while_another_task_runs(self):
        self.pair(); self.merge_on_github(); self.tick()
        nxt = lambda: self.forge.next_step(self.c, list(self.forge.all_tasks()))
        self.assertIn(f"git -C {self.repo} pull", nxt()); self.assertIn("1 queued task(s) wait for your checkout", nxt())
        self.sub("busy", "web", "running")
        self.assertIn(f"git -C {self.repo} pull", nxt())
        self.pull_app(); self.assertNotIn("pull", nxt())

    def test_an_owner_steps_merged_pr_in_another_repo_needs_a_pull_too(self):
        self.sub("device", "app", "approved", owner=True, pr_url=PR, merged=True); self.sub("ui", "web", "queued", ["device"])
        self.merge_on_github()
        out = self.tick()
        self.assertEqual(self.started, [])
        self.assertIn(f"git -C {self.repo} pull", out)

    def test_a_dependency_in_the_same_repo_needs_no_pull(self):
        self.sub("api", "app", "approved", merged=True); self.sub("ui", "app", "queued", ["api"])
        self.merge_on_github()
        self.tick()
        self.assertEqual(self.started, ["7--ui"])   # its worktree starts from the fetched origin

    def test_an_owner_step_and_a_withdrawn_task_in_another_repo_need_no_pull(self):
        self.sub("device", "app", "approved", owner=True); self.sub("old", "app", "withdrawn")
        self.sub("ui", "web", "queued", ["device", "old"])
        self.merge_on_github()
        self.tick()
        self.assertEqual(self.started, ["7--ui"])

    def test_a_repo_with_no_origin_starts_when_its_own_branch_holds_the_work(self):
        self.pair()
        self.git("remote", "remove", "origin")
        self.tick()
        self.assertEqual(self.started, ["7--ui"])

    def test_the_worker_is_not_told_the_other_repos_are_current_without_a_check(self):
        self.pair()
        f, seen = self.forge, []

        class Proc:
            pid = 1
            class stdin:
                write = staticmethod(seen.append); close = staticmethod(lambda: None)
        real_popen = subprocess.Popen
        popen = lambda cmd, *a, **k: Proc() if cmd == ["true"] else real_popen(cmd, *a, **k)
        with mock.patch.object(f, "start_worker", self.real_start), mock.patch.object(f, "claude_cmd", lambda *a, **k: ["true"]), \
                mock.patch.object(subprocess, "Popen", popen):
            self.tick()
        prompt = "".join(seen)
        self.assertIn("OTHER REPOS, READ-ONLY", prompt)
        self.assertNotIn("state on main is current", prompt)
        self.assertIn("they are your checkouts; any dependency of this task that lives in one of them is in it (forge checked)", prompt)
        self.assertNotIn("the work this task depends on is in them", prompt)   # not said of every task: a dependency may be in its own repo, or none


class CloseTestsEveryRepoTest(DependencyCase):
    """forge ticket close runs the branch check, the pull and the test gate in every repo the ticket's subtasks live in (issue 59)."""

    def setUp(self):
        super().setUp()
        f = self.forge; self.c["audit"] = False; self.closed = []; self.gates = []
        inner = f.sh

        def fake_sh(cmd, *a, **k):
            if "gh issue close" in (cmd if isinstance(cmd, str) else " ".join(cmd)):
                self.closed.append(cmd); return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return inner(cmd, *a, **k)

        def fake_gate(c, rname, rpath, test_cmd):
            self.gates.append(rname)
            return (self.results.get(rname, "green"), "boom" if self.results.get(rname, "green") != "green" else "")
        self.results = {}
        for p in (mock.patch.object(f, "sh", fake_sh), mock.patch.object(f, "close_gate", fake_gate),
                  mock.patch("builtins.input", lambda *a: "y")):
            p.start(); self.addCleanup(p.stop)
        # a second mapped repo, web, with its own test command
        self.web_origin, self.web = self.tmp / "web-origin.git", self.tmp / "web"
        self.git("init", "-q", "--bare", "-b", "main", str(self.web_origin), cwd=self.tmp)
        self.git("clone", "-q", str(self.web_origin), str(self.web), cwd=self.tmp)
        for k, v in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            self.git("config", k, v, cwd=self.web)
        (self.web / "w.txt").write_text("start\n")
        self.git("add", ".", cwd=self.web); self.git("commit", "-q", "-m", "start", cwd=self.web); self.git("push", "-q", "-u", "origin", "main", cwd=self.web)
        self.c["repos"] = {"app": {"path": str(self.repo), "test_cmd": "pytest -q"},
                           "web": {"path": str(self.web), "test_cmd": "npm test"}}
        self.c["test_cmd"] = "pytest -q"
        self.subtask("api", "app", str(self.repo))
        self.subtask("ui", "web", str(self.web))

    def subtask(self, sub, repo, repo_path, state="approved"):
        tid = f"7--{sub}"
        self.forge.save(tid, "spec.json", {"id": sub, "ticket": "7", "jira": "7", "goal": sub, "repo": repo, "owner": False, "depends_on": []})
        self.forge.set_state(tid, state, rounds=0, branch=f"feat/7-{sub}", repo_path=repo_path, merged=True)
        return tid

    def close(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try: self.forge.ticket_close(self.c, "7")
            except SystemExit as e: return out.getvalue() + str(e), True
        return out.getvalue(), False

    def test_a_red_second_repo_stops_the_close(self):
        self.results["web"] = "red"
        out, refused = self.close()
        self.assertTrue(refused, out)
        self.assertEqual(self.gates, ["app", "web"])
        self.assertIn("web origin/main is red", out)
        self.assertEqual(self.closed, []); self.assertFalse((self.tmp / "tickets" / "7.closed").exists())

    def test_both_repos_green_closes_and_the_comment_names_each_run(self):
        out, refused = self.close()
        self.assertFalse(refused, out)
        self.assertEqual(self.gates, ["app", "web"])
        self.assertIn("pytest -q green on app main; npm test green on web main.", out)
        self.assertEqual(len(self.closed), 1)
        self.assertIn("npm test green on web main", self.closed[0])

    def test_the_second_repo_must_be_on_the_base_branch(self):
        self.git("checkout", "-q", "-b", "feature", cwd=self.web)
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("not main; switch first", out)
        self.assertEqual(self.closed, [])

    def test_a_withdrawn_subtask_does_not_add_its_repo(self):
        self.forge.set_state("7--ui", "withdrawn")
        self.results["web"] = "red"
        out, refused = self.close()
        self.assertFalse(refused, out)
        self.assertEqual(self.gates, ["app"])
        self.assertIn("pytest -q green on main.", out)   # one repo: the comment reads as before

    def test_a_ticket_in_one_repo_runs_its_tests_once_and_keeps_the_old_comment(self):
        self.forge.save("7--ui", "spec.json", {**self.forge.load("7--ui", "spec.json"), "repo": "app"})
        self.forge.set_state("7--ui", "approved", repo_path=str(self.repo))
        out, refused = self.close()
        self.assertFalse(refused, out)
        self.assertEqual(self.gates, ["app"])
        self.assertIn("2 subtask(s) merged; pytest -q green on main.", out)

    def test_every_repo_is_checked_before_any_tests_run(self):
        self.git("checkout", "-q", "-b", "feature", cwd=self.web)
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("not main; switch first", out)
        self.assertEqual(self.gates, [])   # app is fine, but web's refusal comes before app's tests start

    def test_an_owner_step_without_a_pr_adds_no_repo(self):
        self.forge.save("7--ui", "spec.json", {**self.forge.load("7--ui", "spec.json"), "owner": True})
        out, refused = self.close()
        self.assertFalse(refused, out)
        self.assertEqual(self.gates, ["app"])
        self.assertIn("pytest -q green on main.", out)

    def test_the_audit_goes_into_the_first_repo_that_was_tested(self):
        self.c["audit"] = True; audited = []
        self.forge.save("7--api", "spec.json", {**self.forge.load("7--api", "spec.json"), "owner": True})   # no code: app is not tested
        with mock.patch.object(self.forge, "write_audit", lambda c, key, rpath, **k: audited.append(rpath)):
            out, refused = self.close()
        self.assertFalse(refused, out)
        self.assertEqual(self.gates, ["web"]); self.assertEqual(audited, [str(self.web)])

    def test_with_several_repos_tested_the_audit_still_goes_into_the_first(self):
        self.c["audit"] = True; audited = []
        with mock.patch.object(self.forge, "write_audit", lambda c, key, rpath, **k: audited.append(rpath)):
            out, refused = self.close()
        self.assertFalse(refused, out)
        self.assertEqual(self.gates, ["app", "web"]); self.assertEqual(audited, [str(self.repo)])

    def test_a_subtask_whose_repo_is_no_longer_mapped_refuses_the_close(self):
        del self.c["repos"]["web"]   # renamed or removed in forge.json after the work was done
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("7--ui lives in repo 'web', which forge.json no longer maps", out)
        self.assertEqual(self.gates, []); self.assertEqual(self.closed, [])   # not tested in app instead, not closed

    def test_a_failed_fetch_in_the_second_repo_refuses_the_close(self):
        self.git("remote", "set-url", "origin", str(self.tmp / "gone.git"), cwd=self.web)
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn(f"git fetch origin main failed in {self.web}", out)
        self.assertEqual(self.closed, [])

    def test_commits_not_on_origin_in_the_second_repo_refuse_the_close(self):
        (self.web / "w.txt").write_text("local only\n")
        self.git("commit", "-q", "-am", "local", cwd=self.web)
        out, refused = self.close()
        self.assertTrue(refused, out); self.assertIn("not on origin", out)
        self.assertEqual(self.closed, [])


if __name__ == "__main__":
    unittest.main()
