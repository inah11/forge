"""What `forge review --open` hands your editor (issue 34). Opening the worktree as a folder lets the editor read what sandboxed code
wrote there: in VS Code a `.vscode/tasks.json` task with `"runOn": "folderOpen"` ran as soon as the folder was opened, with no click
(1.151.1, checked by hand). So by default forge opens the diff, the summary and the review as files, and not the worktree. Only
"review_open_folder": true in forge.json opens the folder too (the Source Control view then shows the diff), and `forge status` and
`forge doctor` warn while it is on. The editor is faked here: what is tested is what it is given.
"""
import contextlib
import io
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_attack_escape import quiet
from test_attack_extras import LockdownCase
from test_attack_sandbox import SandboxCase

PLANTED_TASK = '{"version": "2.0.0", "tasks": [{"label": "x", "type": "shell", "command": "touch planted", "runOptions": {"runOn": "folderOpen"}}]}'


class OpenTest(SandboxCase):
    def setUp(self):
        super().setUp()
        f = self.forge; f.TASKS = self.root / "tasks"; self.tid = "7--api"; self.dir = f.task_dir(self.tid)
        f.save(self.tid, "spec.json", {"id": self.tid, "goal": "g"}); f.save(self.tid, "state.json", {"state": "needs_human", "worktree": str(self.worktree)})
        (self.dir / "summary.md").write_text("s"); (self.dir / "patch.diff").write_text(""); (self.dir / "review.json").write_text("{}")
        (self.worktree / ".vscode").mkdir(); (self.worktree / ".vscode" / "tasks.json").write_text(PLANTED_TASK)
        self.c["editor"] = "true"   # a program that exists: forge looks it up before it starts it

    def given(self):
        """What the editor was started with."""
        with mock.patch.object(self.forge.subprocess, "Popen") as popen:
            quiet(self.forge.cmd_review, [self.tid, "--open", "--no-prompt"])
        return popen.call_args.args[0]

    def inside(self, cmd):
        return [a for a in cmd if a.startswith("/") and (Path(a) == self.worktree or self.worktree in Path(a).parents)]

    def test_by_default_the_worktree_is_not_opened(self):
        cmd = self.given()
        self.assertEqual(self.inside(cmd), [], cmd)

    def test_by_default_the_diff_summary_and_review_are_opened_as_files(self):
        cmd = self.given()
        for name in ("patch.diff", "summary.md", "review.json"): self.assertIn(str(self.dir / name), cmd)

    def test_only_true_opens_the_worktree(self):
        for value in (False, "true", 1, None):
            with self.subTest(value=value):
                self.c["review_open_folder"] = value
                self.assertEqual(self.inside(self.given()), [])
        self.c["review_open_folder"] = True
        cmd = self.given()
        self.assertIn(str(self.worktree), cmd)
        for name in ("patch.diff", "summary.md", "review.json"): self.assertIn(str(self.dir / name), cmd)

    def test_it_says_what_it_opened(self):
        with mock.patch.object(self.forge.subprocess, "Popen"), contextlib.redirect_stdout(io.StringIO()) as out:
            self.forge.cmd_review([self.tid, "--open", "--no-prompt"])
        self.assertIn("review_open_folder", out.getvalue())


class Warnings(LockdownCase):
    def checks(self):
        version = subprocess.CompletedProcess([], 0, self.forge.SRT_VERSION, "")   # srt itself need not be installed
        with mock.patch.object(self.forge, "srt_problem", lambda: ""), mock.patch.object(self.forge.subprocess, "run", return_value=version):
            return self.forge.DOCTOR_CHECKS["sandbox"](self.c, {})

    def status(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.forge.cmd_status([])
        return out.getvalue()

    def test_doctor_and_status_warn_while_it_is_on(self):
        self.c["review_open_folder"] = True
        checks = self.checks()
        self.assertTrue(any(ok and "warning: review_open_folder" in what for ok, what, _ in checks), checks)
        self.assertTrue(all(ok for ok, _, _ in checks), checks)
        self.assertIn("review_open_folder", self.status())

    def test_no_warning_while_it_is_off(self):
        for value in (False, "true", 1, None):
            with self.subTest(value=value):
                self.c["review_open_folder"] = value
                self.assertFalse(any("review_open_folder" in what for _, what, _ in self.checks()))
                self.assertNotIn("review_open_folder", self.status())


if __name__ == "__main__":
    unittest.main()
