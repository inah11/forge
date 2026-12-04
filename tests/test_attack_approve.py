"""Planted attacks on `forge approve` (issue 13): the worktree changes after the diff you review was saved (the test run, the
reviewer, a process left running), and approve commits what is there now. It must commit only what the saved diff showed.
"""
import contextlib
import io
import os
import unittest
from unittest import mock

from test_attack_escape import git
from test_attack_review import ReviewCase


class ApproveCase(ReviewCase):
    def setUp(self):
        super().setUp()
        who = {"GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com"}
        p = mock.patch.dict(os.environ, who); p.start(); self.addCleanup(p.stop)
        self.c["max_red_rounds"] = 0   # a red run goes straight to you: no model is needed to reach `needs_human`
        self.start = git(self.worktree, "rev-parse", "HEAD")
        self.forge.set_state(self.tid, "running", branch="feat/7")
        (self.worktree / "app.py").write_text("reviewed\n")

    def round(self, gate=None):
        """One finished worker round, up to waiting for you."""
        self.reap(gate or mock.Mock(return_value=("red", "x")))
        self.assertEqual(self.state()["state"], "needs_human")

    def approve(self):
        """Returns what approve said when it refused, else None."""
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            try: self.forge.cmd_approve([self.tid, "-m", "m"])
            except SystemExit: return err.getvalue()

    def review(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.forge.cmd_review([self.tid, "--no-prompt", *args])
        return out.getvalue()

    def assert_refused(self):
        said = self.approve()
        self.assertIsNotNone(said, "approve committed")
        self.assertIn("--refresh", said)
        self.assertEqual(git(self.worktree, "rev-list", "--count", f"{self.start}..HEAD"), self.commits)
        self.assertEqual(git(self.worktree, "diff", "--cached", "--name-only"), "", "approve left things staged")
        self.assertEqual(self.state()["state"], "needs_human")

    commits = "0"


class ChangedAfterReviewTest(ApproveCase):
    def test_an_unchanged_worktree_is_approved(self):
        (self.worktree / "FORGE_SUMMARY.md").write_text("done\n"); (self.worktree / "README.md").unlink()
        self.round()
        self.assertIsNone(self.approve())
        self.assertEqual(git(self.worktree, "diff", "--name-status", self.start, "HEAD").split(), ["D", "README.md", "A", "app.py"])

    def test_any_change_after_the_diff_was_saved_is_refused(self):
        plant = {"a new file": lambda w: (w / "planted.py").write_text("x\n"),
                 "an edit of a reviewed file": lambda w: (w / "app.py").write_text("planted\n"),
                 "an edit of an untouched file": lambda w: (w / "README.md").write_text("planted\n"),
                 "a deletion": lambda w: (w / "README.md").unlink(),
                 "an executable bit": lambda w: (w / "app.py").chmod(0o755),
                 "a link in place of a file": lambda w: ((w / "app.py").unlink(), (w / "app.py").symlink_to("/etc/hosts"))}
        self.round()
        for what, change in plant.items():
            with self.subTest(what):
                change(self.worktree)
                self.assert_refused()
                git(self.worktree, "reset", "-q", "--hard", self.start); git(self.worktree, "clean", "-qfd")
                (self.worktree / "app.py").write_text("reviewed\n")

    def test_a_commit_made_after_the_review_is_refused(self):
        self.round()
        git(self.worktree, "commit", "-q", "--allow-empty", "-m", "planted")
        self.commits = "1"
        self.assert_refused()

    def test_a_change_between_the_check_and_the_staging_is_refused(self):
        self.round()
        saved = self.state()["reviewed"]
        (self.worktree / "planted.py").write_text("x\n")
        with mock.patch.object(self.forge, "commit_snapshot", lambda wt: saved):   # the check saw the reviewed files
            self.assert_refused()

    def test_what_the_test_run_wrote_is_in_the_diff_you_review(self):
        def gate(cmd, cwd):
            (self.worktree / "from_tests.py").write_text("WRITTEN-BY-THE-TEST-RUN\n"); return "red", "x"

        self.round(gate)
        self.assertIn("WRITTEN-BY-THE-TEST-RUN", self.patch())
        self.assertIsNone(self.approve())

    def test_a_worktree_still_changing_while_the_diff_is_saved_cannot_be_approved(self):
        real = self.forge.worktree_diff

        def diff(wt):
            out = real(wt); (self.worktree / "late.py").write_text(f"{len(list(self.worktree.iterdir()))}\n"); return out

        with mock.patch.object(self.forge, "worktree_diff", diff): self.round()
        self.assert_refused()


class RefreshTest(ApproveCase):
    def test_refresh_shows_the_new_diff_and_then_approve_works(self):
        self.round()
        (self.worktree / "app.py").write_text("MY-OWN-FIX\n")
        self.assert_refused()
        shown = self.review("--refresh")
        self.assertIn("MY-OWN-FIX", shown)
        self.assertIsNone(self.approve())
        self.assertEqual(git(self.worktree, "show", "HEAD:app.py"), "MY-OWN-FIX")

    def test_a_task_saved_before_forge_recorded_this_needs_a_refresh(self):
        self.round()
        self.forge.set_state(self.tid, "needs_human", reviewed=None)
        self.assert_refused()
        self.review("--refresh")
        self.assertIsNone(self.approve())

    def test_a_plain_review_does_not_accept_the_change(self):
        self.round()
        (self.worktree / "planted.py").write_text("x\n")
        self.review(); self.review("--diff")
        self.assert_refused()

    def test_the_reviewers_verdict_is_not_carried_over_to_a_changed_diff(self):
        self.round()
        self.forge.set_state(self.tid, "needs_human", last_verdict="APPROVE")
        self.review("--refresh")   # nothing changed: the verdict still stands
        self.assertEqual(self.state()["last_verdict"], "APPROVE")
        (self.worktree / "app.py").write_text("other\n")
        self.assertIn("earlier diff", self.review("--refresh"))
        self.assertIsNone(self.state()["last_verdict"])
        self.assertIn("earlier diff", self.review())


if __name__ == "__main__":
    unittest.main()
