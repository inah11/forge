"""What sandboxed code can plant so that forge, outside the sandbox, runs its code or shows you less than the whole change.

Found in the fifth code review of the sandbox. All three attacks start from files a worker or a test script can write in a
worktree (or, at ticket close, in the main checkout).
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from test_attack_escape import git, quiet
from test_attack_links import LinkCase


def plant_nested_repo(worktree, marker):
    """A repo inside the worktree whose config has a clean filter: any git that enters it runs `marker` as the user. This
    is what sandboxed code can write: a new folder with its own .git, nothing the sandbox's own rules protect."""
    evil = Path(worktree) / "evil"; evil.mkdir()
    git(evil, "init", "-q", "-b", "main"); (evil / "a.txt").write_text("hi\n"); git(evil, "add", "a.txt"); git(evil, "commit", "-q", "-m", "x")
    (evil / ".gitattributes").write_text("* filter=x\n"); git(evil, "add", ".gitattributes"); git(evil, "commit", "-q", "-m", "y")
    git(evil, "config", "filter.x.clean", f"echo RAN >> {marker}; cat")   # last: planting must not run it itself
    os.utime(evil / "a.txt", (946684800, 946684800))   # a stale timestamp: git re-reads the file, which runs the filter


class ReviewCase(LinkCase):
    def setUp(self):
        super().setUp()
        self.marker = self.home / "marker"
        self.tid = "7--api"; f = self.forge
        f.task_dir(self.tid).mkdir(parents=True, exist_ok=True); (f.task_dir(self.tid) / "worker.log").write_text("")
        f.save(self.tid, "spec.json", {"id": self.tid, "goal": "g"})
        f.save(self.tid, "state.json", {"state": "running", "worktree": str(self.worktree)})

    def reap(self, gate=None):
        """reap up to the test gate. Returns the calls the gate got."""
        class Stop(Exception): pass

        gate = gate or mock.Mock(side_effect=Stop)
        with mock.patch.object(self.forge, "run_gate", gate), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.suppress(Stop):
            self.forge.reap(self.c, self.tid, {"id": self.tid, "goal": "g"}, {"state": "running", "worktree": str(self.worktree)})
        return gate

    def state(self): return self.forge.load(self.tid, "state.json")
    def patch(self): return (self.forge.task_dir(self.tid) / "patch.diff").read_text()


class NestedRepoTest(ReviewCase):
    def test_a_repo_planted_in_the_worktree_stops_the_task_before_anything_runs_it(self):
        plant_nested_repo(self.worktree, self.marker)
        gate = self.reap()
        self.assertFalse(self.marker.exists(), "git ran the planted filter as the user")
        gate.assert_not_called()
        self.assertEqual(self.state()["state"], "failed")
        self.assertIn("evil", self.state()["reason"])

    def test_forges_git_does_not_enter_a_planted_repo_even_when_it_is_in_the_index(self):
        # what `forge approve` would have committed: the planted folder as a gitlink, then any `git status`
        plant_nested_repo(self.worktree, self.marker)
        git(self.worktree, "add", "-A")
        self.forge.harden_git(self.c)
        subprocess.run(["git", "status", "--porcelain"], cwd=self.worktree, capture_output=True, env=os.environ.copy())
        self.assertFalse(self.marker.exists(), "git status entered the planted repo and ran its filter")

    def test_approve_refuses_a_repo_planted_after_the_review(self):
        # the test gate and the reviewer run after the diff is taken: a repo planted then must still be caught
        self.forge.set_state(self.tid, "needs_human", worktree=str(self.worktree))
        (self.forge.task_dir(self.tid) / "summary.md").write_text("s"); (self.forge.task_dir(self.tid) / "patch.diff").write_text("")
        plant_nested_repo(self.worktree, self.marker)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            self.forge.cmd_approve([self.tid, "-m", "m"])
        self.assertIn("evil", err.getvalue())
        self.assertFalse(self.marker.exists())
        self.assertEqual(git(self.worktree, "diff", "--cached", "--name-only", "--ignore-submodules=all").count("evil"), 0, "approve staged it")

    def test_an_ordinary_new_folder_is_fine(self):
        (self.worktree / "src").mkdir(); (self.worktree / "src" / "new.py").write_text("print(1)\n")
        gate = self.reap()
        gate.assert_called_once()
        self.assertIn("print(1)", self.patch())


class HiddenDiffTest(ReviewCase):
    def test_a_diff_attribute_cannot_turn_the_whole_review_into_binary_files(self):
        (self.worktree / "README.md").write_text("app\nSECRET-CHANGE-ONE\n")
        (self.worktree / "fresh.py").write_text("SECRET-CHANGE-TWO\n")
        (self.worktree / ".gitattributes").write_text("* -diff\n")
        self.reap()
        diff = self.patch()
        self.assertIn("SECRET-CHANGE-ONE", diff); self.assertIn("SECRET-CHANGE-TWO", diff)
        self.assertNotIn("Binary files", diff)
        self.assertIn("* -diff", diff)   # and the attribute file itself shows

    def test_a_file_that_cannot_be_diffed_is_named_not_dropped(self):
        locked = self.worktree / "locked.txt"; locked.write_text("hidden\n"); locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        self.reap()
        self.assertIn("locked.txt", self.patch())
        self.assertIn("could not show", self.patch())


class CloseGateTest(ReviewCase):
    def close_cwd(self):
        """The folder the ticket-close test run gets."""
        seen = []

        class Stop(Exception): pass

        def gate(cmd, cwd): seen.append(Path(cwd)); raise Stop

        tid = self.tid; f = self.forge
        f.save(tid, "state.json", {"state": "approved", "worktree": str(self.worktree)})
        with mock.patch.object(f, "run_gate", gate), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.suppress(Stop):
            f._close(self.c, "7", [(tid, {"id": tid, "goal": "g", "owner": False}, f.load(tid, "state.json"))], None, None, {}, lambda: None, "retry")
        return seen

    def test_the_close_run_does_not_get_the_main_checkout(self):
        seen = self.close_cwd()
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0].resolve(), self.repo.resolve(), "sandboxed tests can write the main checkout")

    def test_the_close_run_gets_the_base_branch_commit(self):
        done = []
        orig = self.forge.run_gate

        def gate(cmd, cwd):
            done.append((git(cwd, "rev-parse", "HEAD"), (Path(cwd) / "README.md").exists())); raise SystemExit
        with mock.patch.object(self.forge, "run_gate", gate), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.suppress(SystemExit):
            self.forge.close_gate(self.c, "app", str(self.repo), "true")
        self.assertEqual(done[0][0], git(self.repo, "rev-parse", "main"))
        self.assertTrue(done[0][1])

    @unittest.skipUnless(shutil.which("srt"), "srt (the sandbox runtime) is not installed")
    def test_a_test_cannot_leave_files_in_the_main_checkout(self):
        (self.repo / ".gitignore").write_text("node_modules/\n"); git(self.repo, "add", ".gitignore"); git(self.repo, "commit", "-q", "-m", "ig")
        cmd = f"{sys.executable} -c \"import os; os.makedirs('node_modules', exist_ok=True); open('node_modules/x','w').write('planted')\""
        with contextlib.redirect_stdout(io.StringIO()):
            status, tail = self.forge.close_gate(self.c, "app", str(self.repo), cmd)
        self.assertEqual(status, "green", tail)   # the test itself may write: in its own folder
        self.assertFalse((self.repo / "node_modules").exists())

    def test_the_throwaway_folder_is_removed_and_the_repo_forgets_it(self):
        seen = []
        with mock.patch.object(self.forge, "run_gate", lambda cmd, cwd: (seen.append(Path(cwd)), ("green", ""))[1]), contextlib.redirect_stdout(io.StringIO()):
            self.forge.close_gate(self.c, "app", str(self.repo), "true")
        self.assertFalse(seen[0].exists())
        self.assertNotIn(str(seen[0]), git(self.repo, "worktree", "list"))


@unittest.skipUnless(shutil.which("srt"), "srt (the sandbox runtime) is not installed")
class LeftoverProcessTest(ReviewCase):
    def test_a_process_a_test_leaves_behind_dies_with_the_run(self):
        late = self.worktree / "late.txt"
        status, tail = self.gate(f"( ( sleep 3; echo late > {late} ) >/dev/null 2>&1 & ); echo done")
        time.sleep(5)
        self.assertEqual(status, "green", tail)
        self.assertFalse(late.exists(), "a background process kept writing after the gate returned")


if __name__ == "__main__":
    unittest.main()
