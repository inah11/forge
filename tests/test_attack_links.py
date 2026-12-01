"""Planted links: sandboxed code may write a worktree, and the main checkout while the gate runs there at ticket close. forge
reads and writes in those folders unsandboxed, so a link left there must never take it outside.

Found in the code review of the sandbox. "outside" below is anything sandboxed code cannot reach itself.
"""
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_attack_escape import git, quiet
from test_attack_sandbox import KEY_TEXT, SandboxCase


class LinkCase(SandboxCase):
    def setUp(self):
        super().setUp()
        self.key = self.home / ".ssh" / "id_ed25519"
        self.rc = self.home / ".zshrc"; self.rc.write_text("mine\n")
        self.outside = self.home / "outside"; self.outside.mkdir()
        self.forge.TASKS = self.root / "tasks"; self.forge.LOGS = self.root / "logs"; self.forge.WT_ROOT = self.root / ".worktrees"
        (self.root / "tickets").mkdir(exist_ok=True)
        signal.signal(signal.SIGALRM, lambda *a: (_ for _ in ()).throw(AssertionError("forge hung on a planted file")))
        signal.alarm(30); self.addCleanup(signal.alarm, 0)

    def link(self, at, to):
        at.parent.mkdir(parents=True, exist_ok=True); at.symlink_to(to)

    def untouched(self):
        self.assertEqual(self.rc.read_text(), "mine\n"); self.assertEqual(self.key.read_text(), KEY_TEXT)


class WorkerSummaryTest(LinkCase):
    """forge reads the worker's FORGE_SUMMARY.md and diff, shows them to the reviewer and puts the summary in the PR."""

    def reap(self):
        tid = "7--api"; self.forge.task_dir(tid).mkdir(parents=True, exist_ok=True)
        (self.forge.task_dir(tid) / "worker.log").write_text("")

        class Stop(Exception): pass

        with mock.patch.object(self.forge, "run_gate", mock.Mock(side_effect=Stop)), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.suppress(Stop):
            self.forge.reap(self.c, tid, {"id": tid, "goal": "g"}, {"state": "running", "worktree": str(self.worktree)})
        d = self.forge.task_dir(tid)
        return (d / "summary.md").read_text(), (d / "patch.diff").read_text()

    def test_a_summary_that_is_a_link_is_not_followed(self):
        self.link(self.worktree / "FORGE_SUMMARY.md", self.key)
        summary, diff = self.reap()
        self.assertNotIn(KEY_TEXT, summary + diff)
        self.assertIn("not an ordinary file", summary)

    def test_a_pipe_or_a_folder_as_the_summary_does_not_stop_forge(self):
        for make in (os.mkfifo, os.mkdir):
            with self.subTest(make.__name__):
                subprocess.run(["rm", "-rf", str(self.worktree / "FORGE_SUMMARY.md")], check=True)
                make(self.worktree / "FORGE_SUMMARY.md")
                self.assertIn("not an ordinary file", self.reap()[0])
                subprocess.run(["rm", "-rf", str(self.worktree / "FORGE_SUMMARY.md")], check=True)

    def test_a_huge_summary_is_cut_and_a_normal_one_kept(self):
        (self.worktree / "FORGE_SUMMARY.md").write_text("did it ✓\n")
        self.assertEqual(self.reap()[0], "did it ✓\n")
        (self.worktree / "FORGE_SUMMARY.md").write_text("x" * 3_000_000)
        summary = self.reap()[0]
        self.assertLess(len(summary), 150_000); self.assertIn("cut", summary)

    def test_a_file_name_with_spaces_cannot_pull_an_outside_file_into_the_diff(self):
        planted = self.worktree / f"x {self.key.parent}"
        planted.mkdir(parents=True); (planted / self.key.name).write_text("decoy\n")
        (self.worktree / "two words.txt").write_text("NEW-LINE\n")
        diff = self.reap()[1]
        self.assertNotIn(KEY_TEXT, diff)
        self.assertIn("NEW-LINE", diff); self.assertIn("decoy", diff)


class SeedTest(LinkCase):
    """A new worktree gets the main checkout's untracked build files, and agents read the worktree."""

    def seed(self):
        wt = self.root / ".worktrees" / "9--new"; wt.mkdir(exist_ok=True)
        quiet(self.forge.seed_worktree, self.c, "app", str(self.repo), wt)
        return wt

    def test_planted_links_in_the_main_checkout_are_not_copied(self):
        self.c["repos"] = {"app": {"path": str(self.repo), "seed": ["conf/id_ed25519"]}}
        self.link(self.repo / "local.properties", self.key)
        self.link(self.repo / "conf", self.key.parent)
        wt = self.seed()
        for name in ("local.properties", "conf/id_ed25519"):
            self.assertFalse((wt / name).exists(), name)

    def test_ordinary_files_are_still_seeded_with_their_mode(self):
        (self.repo / "local.properties").write_text("sdk=1\n"); (self.repo / "local.properties").chmod(0o600)
        wt = self.seed()
        self.assertEqual((wt / "local.properties").read_text(), "sdk=1\n")
        self.assertEqual((wt / "local.properties").stat().st_mode & 0o777, 0o600)

    def test_a_link_already_in_the_worktree_is_not_written_through(self):
        (self.repo / "local.properties").write_text("sdk=1\n")
        wt = self.root / ".worktrees" / "9--new"; self.link(wt / "local.properties", self.outside / "made")
        self.seed()
        self.assertFalse((self.outside / "made").exists())


class AuditWriteTest(LinkCase):
    """forge ticket close runs the gate in the main checkout, then writes the audit there."""

    def write(self):
        f = self.forge
        self.published = []
        task = ("7--api", {"jira": "7"}, {"state": "approved"})
        f.task_dir("7--api").mkdir(parents=True, exist_ok=True); (f.task_dir("7--api") / "owner-run.md").write_text("run\n")
        with mock.patch.object(f, "render_audit", lambda c, k: "AUDIT\n"), mock.patch.object(f, "plan_for_repo", lambda c, k: "{}"), \
                mock.patch.object(f, "all_tasks", lambda: [task]), mock.patch.object(f, "write_tutorial", lambda *a: None), \
                mock.patch.object(f, "publish_files", lambda c, rp, key, branch, files, *a, **k: self.published.extend(files)):
            quiet(f._write_audit, self.c, "7", str(self.repo))

    def test_links_in_place_of_the_audit_files_are_replaced_not_written_through(self):
        out = self.repo / "docs" / "forge" / "7"
        for name in ("audit.md", "plan.json", "owner-run-api.md"):
            self.link(out / name, self.rc)
        self.link(out / "dangling.md", self.outside / "none")
        self.link(out / "notes.md", self.key)
        self.write(); self.untouched()
        self.assertEqual((out / "audit.md").read_text(), "AUDIT\n"); self.assertFalse((out / "audit.md").is_symlink())
        self.assertEqual(sorted(self.published), [f"docs/forge/7/{n}" for n in ("audit.md", "owner-run-api.md", "plan.json")])

    def test_a_linked_folder_on_the_way_stops_forge(self):
        for at in ("docs", "docs/forge", "docs/forge/7"):
            with self.subTest(at):
                subprocess.run(["rm", "-rf", str(self.repo / "docs")], check=True)
                self.link(self.repo / at, self.outside)
                with self.assertRaises(SystemExit):
                    self.write()
                self.assertEqual(list(self.outside.iterdir()), [])

    def test_the_review_does_not_show_what_a_link_points_to(self):
        self.link(self.repo / "docs" / "forge" / "7" / "audit.md", self.key)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch("builtins.input", lambda *a: "y"):
            with self.assertRaises(SystemExit):
                self.forge.review_files(self.c, self.repo, ["docs/forge/7/audit.md"], "again")
        self.assertNotIn(KEY_TEXT, out.getvalue()); self.untouched()

    def test_putting_files_back_removes_nothing_outside(self):
        (self.outside / "audit.md").write_text("keep")
        self.link(self.repo / "docs" / "forge" / "7", self.outside)
        self.forge.restore_files(self.repo, ["docs/forge/7/audit.md"])
        self.assertEqual((self.outside / "audit.md").read_text(), "keep")

    def test_the_tutorial_is_not_written_through_a_link(self):
        dest = self.repo / "docs" / "forge" / "7" / "tutorial.md"; self.link(dest, self.rc)
        real = subprocess.run
        model = lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "Like a librarian."}), "") if cmd[0] == "claude" else real(cmd, *a, **k)
        with mock.patch.object(self.forge.subprocess, "run", model), mock.patch.object(self.forge, "ledger_record", mock.Mock()), \
                mock.patch.object(self.forge, "ticket_diff", lambda c, k: ""), mock.patch.object(self.forge, "plan_for_repo", lambda c, k: "{}"):
            quiet(self.forge.write_tutorial, self.c, "7", str(self.repo), "AUDIT")
        self.untouched(); self.assertIn("librarian", dest.read_text())


class ReadIntoPromptTest(LinkCase):
    """Files forge puts into a model's prompt, and from there possibly into something published."""

    def test_regenerating_a_tutorial_does_not_read_a_linked_audit(self):
        self.link(self.repo / "docs" / "forge" / "7" / "audit.md", self.key)
        seen = []
        task = ("7--api", {"jira": "7"}, {"state": "approved"})
        with mock.patch.object(self.forge, "all_tasks", lambda: [task]), mock.patch.object(self.forge, "render_audit", lambda c, k: "RENDERED"), \
                mock.patch.object(self.forge, "write_tutorial", lambda c, key, rpath, audit: seen.append(audit)):
            with self.assertRaises(SystemExit):
                quiet(self.forge.cmd_tutorial, ["7"])
        self.assertEqual(seen, ["RENDERED"])

    def test_decision_documents_in_the_repo_are_not_read_through_links(self):
        self.link(self.repo / "docs" / "decisions" / "p-items.md", self.key)
        self.link(self.repo / "docs" / "decisions.md", self.key)
        self.c["decisions_doc"] = str(self.repo / "docs" / "decisions.md")
        context = quiet(self.forge.decisions_context, self.c, "ticket", str(self.repo))
        self.assertNotIn(KEY_TEXT, context)

    def test_discovery_does_not_read_a_linked_document(self):
        doc = self.repo / "design.md"; self.link(doc, self.key)
        self.c["plans_dir"] = str(self.tmp / "plans")
        role = mock.Mock(return_value={})
        with mock.patch.object(self.forge, "run_role", role), self.assertRaises(SystemExit):
            quiet(self.forge.cmd_discover, [str(doc), "--project", "p"])
        role.assert_not_called()

    def test_answers_are_not_written_through_a_link_that_replaced_the_document(self):
        self.c["plans_dir"] = str(self.tmp / "plans")
        d = self.forge.disc_dir(self.c, "p")
        (d / "questions.json").write_text(json.dumps({"blocking": [{"id": "D1", "question": "q?"}]}))
        (d / "status.json").write_text(json.dumps({"doc": str(self.repo / "design.md")}))
        self.link(self.repo / "design.md", self.rc)
        with mock.patch("builtins.input", lambda *a: "yes"), self.assertRaises(SystemExit):
            quiet(self.forge.cmd_discover_answer, self.c, "p", None)
        self.untouched()


class BacklogRulesTest(LinkCase):
    def approve(self, *flags):
        self.c["plans_dir"] = str(self.tmp / "plans"); self.c["repos"] = {"app": str(self.repo)}
        d = self.forge.disc_dir(self.c, "p")
        (d / "backlog.json").write_text(json.dumps({"stories": [{"id": "S1", "title": "t"}], "order": ["S1"]})); (d / "challenger.json").write_text(json.dumps({"verdict": "PASS"}))
        (d / "CLAUDE.app.md").write_text("NEW-RULES\n")
        quiet(self.forge.cmd_backlog, ["approve", "p", "--no-create", *flags])

    def test_claude_md_is_not_written_through_a_link(self):
        self.link(self.repo / "CLAUDE.md", self.outside / "made")
        self.approve()
        self.assertFalse((self.outside / "made").exists())
        self.approve("--overwrite-claude-md")
        self.assertFalse((self.outside / "made").exists())
        self.assertEqual((self.repo / "CLAUDE.md").read_text(), "NEW-RULES\n"); self.assertFalse((self.repo / "CLAUDE.md").is_symlink())


class OwnerEvidenceTest(LinkCase):
    """An owner run reads test results out of the main checkout, and removes the previous run's."""

    def test_links_in_the_checkout_lead_nowhere(self):
        f = self.forge; tid = "7--api"
        (self.outside / "old.xml").write_text("<testsuite/>")
        self.link(self.repo / "build" / "results", self.outside)           # a linked folder of results
        self.link(self.repo / "build" / "own" / "TEST-key.xml", self.key)  # a linked result
        spec = {"id": tid, "owner_run": {"steps": [{"run": "mkdir -p build/own && echo '<testsuite/>' > build/own/TEST-ok.xml && ln -sf '%s' build/own/TEST-late.xml" % self.key,
                                                    "expect_tests": True}], "evidence": ["build/*/*.xml"], "checks": []}}
        f.save(tid, "spec.json", spec); f.save(tid, "state.json", {"state": "owner"})
        with mock.patch.object(f, "check_identity", mock.Mock()), contextlib.suppress(SystemExit):
            quiet(f.cmd_owner, ["run", tid, "--no-post"])
        self.assertEqual((self.outside / "old.xml").read_text(), "<testsuite/>")
        copied = {p.name: p.read_text() for p in (f.task_dir(tid) / "evidence").rglob("*") if p.is_file()}
        self.assertIn("TEST-ok.xml", copied)
        self.assertNotIn(KEY_TEXT, "".join(copied.values()))

    def test_measurements_and_test_sources_are_not_read_through_links(self):
        (self.key).write_text("latency 5\n")
        self.link(self.repo / "stats.txt", self.key)
        self.assertIsNone(quiet(self.forge.stats_from_file, str(self.repo), "stats.txt", r"latency (\d+)"))
        self.assertEqual(quiet(self.forge.test_class_facts, str(self.repo), "stats.txt"), {})


if __name__ == "__main__":
    unittest.main()
