"""`forge ticket close` on a checkout whose main stays behind origin must stop with a reason, not crash (issue 62).

Close ran `git pull --ff-only` and ignored the result. When the pull could not move main (files in the way, or no upstream) the audit that
origin already has was rendered again, and the publish step crashed on `git checkout -B forge/N-audit origin/main` after your "y",
leaving the new files behind. Now close stops before the tests and before anything is written, and a failed checkout leaves nothing.

A real local git origin; only `gh`, the test gate and the model are faked (as in test_attack_audit).
"""
import test_attack_audit as audit_tests


class BehindCase(audit_tests.PublishCase):
    def audit_on_origin(self):
        """An earlier close published the audit: origin/main has it, this checkout does not."""
        other = self.tmp / "other"
        self.git("clone", "-q", str(self.origin), str(other), cwd=self.tmp)
        for k, v in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")): self.git("config", k, v, cwd=other)
        d = other / "docs" / "forge" / "7"; d.mkdir(parents=True); (d / "audit.md").write_text("AUDIT FROM THE EARLIER CLOSE\n")
        self.git("add", "docs", cwd=other); self.git("commit", "-q", "-m", "audit", cwd=other); self.git("push", "-q", cwd=other)

    def leftover(self):
        """What an interrupted close left in the checkout: the audit file, untracked."""
        d = self.repo / "docs" / "forge" / "7"; d.mkdir(parents=True); (d / "audit.md").write_text("LEFTOVER\n")

    def no_audit_branch(self):
        return "forge/7-audit" not in self.git("branch", "--list", "forge/7-audit")


class MainThatStaysBehindTest(BehindCase):
    def test_files_in_the_way_of_the_pull_stop_close_before_anything_is_written(self):
        self.audit_on_origin(); self.leftover()
        out, stopped = self.close("y")
        self.assertTrue(stopped, out)
        self.assertIn("behind", out); self.assertIn("could not", out)
        self.assertIn("docs/forge/7/audit.md", out)   # git's own reason is shown
        self.assertIn("forge ticket close 7", out)
        self.assertEqual((self.repo / "docs/forge/7/audit.md").read_text(), "LEFTOVER\n")   # nothing was rendered over it
        self.assertEqual(self.git("status", "--porcelain").strip(), "?? docs/")
        self.assertTrue(self.no_audit_branch())
        self.assertEqual([l for l in self.gh if "pr create" in l or "issue close" in l], [])
        self.assertFalse((self.tmp / "tickets" / "7.closed").exists())

    def test_a_main_with_no_upstream_is_told_how_to_set_one(self):
        self.audit_on_origin()
        self.git("branch", "--unset-upstream")
        out, stopped = self.close("y")
        self.assertTrue(stopped, out)
        self.assertIn("git branch -u origin/main", out)
        self.assertEqual(self.git("status", "--porcelain").strip(), "")
        self.assertTrue(self.no_audit_branch())
        self.assertFalse((self.tmp / "tickets" / "7.closed").exists())

    def test_your_own_uncommitted_edit_is_not_called_a_file_to_remove(self):
        other = self.tmp / "other2"
        self.git("clone", "-q", str(self.origin), str(other), cwd=self.tmp)
        for k, v in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")): self.git("config", k, v, cwd=other)
        (other / "README.md").write_text("changed on origin\n"); self.git("commit", "-q", "-am", "readme", cwd=other); self.git("push", "-q", cwd=other)
        (self.repo / "README.md").write_text("my edit, not committed\n")   # git refuses the pull to protect it
        out, stopped = self.close("y")
        self.assertTrue(stopped, out)
        self.assertIn("stash", out)
        self.assertNotIn("remove the files", out)
        self.assertEqual((self.repo / "README.md").read_text(), "my edit, not committed\n")

    def test_the_pull_error_cannot_fake_a_line(self):
        self.audit_on_origin(); self.leftover()
        out, stopped = self.close("y")
        self.assertTrue(stopped, out)
        stop = [l for l in out.splitlines() if "behind" in l]
        self.assertEqual(len(stop), 1, out)   # git's multi-line error is squeezed onto the one line


class ACheckoutThatFailsLeavesNothingTest(BehindCase):
    def test_publish_files_stops_cleanly_and_removes_what_it_wrote(self):
        self.audit_on_origin()
        self.git("fetch", "-q", "origin")   # origin/main has docs/forge/7/audit.md; local main does not
        self.leftover()                     # forge's own rendering, untracked, at a path origin/main has
        out, stopped = self.run_forge(lambda: self.forge.publish_files(self.c, self.repo, "7", "forge/7-audit", ["docs/forge/7/audit.md"], "audit", "body"), ["y"])
        self.assertTrue(stopped, out)
        self.assertIn("forge ticket close 7", out)
        self.assertFalse((self.repo / "docs/forge/7/audit.md").exists())   # the files it wrote are gone
        self.assertEqual(self.git("status", "--porcelain").strip(), "")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD").strip(), "main")
        self.assertTrue(self.no_audit_branch())
        self.assertEqual([l for l in self.gh if "pr create" in l], [])


class UnchangedBehaviourTest(BehindCase):
    def test_a_main_with_commits_origin_lacks_is_still_refused_as_diverged(self):
        self.audit_on_origin()
        (self.repo / "local.txt").write_text("x\n"); self.git("add", "local.txt"); self.git("commit", "-q", "-m", "local")
        out, stopped = self.close("y")
        self.assertTrue(stopped, out)
        self.assertIn("diverged", out); self.assertIn("not on origin", out)

    def test_a_main_that_is_behind_but_pulls_fine_closes_with_the_audit_origin_has(self):
        self.audit_on_origin()
        out, stopped = self.close("y")   # nothing to review: the audit is on base, so only the comment is asked about
        self.assertFalse(stopped, out)
        self.assertIn("audit already committed", out)
        self.assertTrue((self.tmp / "tickets" / "7.closed").exists())
        self.assertEqual([l for l in self.gh if "pr create" in l], [])
