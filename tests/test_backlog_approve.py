"""On a fresh clone there is no tickets/ folder (issue 46): backlog approve must still work, and a folder that cannot be made
must stop it before anything is created on the tracker. (ticket close without the folder: test_attack_audit.py.)"""
import contextlib
import io
import json
import subprocess

from test_attack_refiner import TrackerPostCase


class FreshCloneApproveTest(TrackerPostCase):
    def setUp(self):
        super().setUp()
        self.issue = 40
        d = self.forge.disc_dir(self.c, "demo")
        stories = [{"id": "S1", "title": "one"}, {"id": "S2", "title": "two", "depends_on": ["S1"]}]
        (d / "backlog.json").write_text(json.dumps({"stories": stories, "order": ["S1", "S2"]}))
        (d / "challenger.json").write_text(json.dumps({"verdict": "PASS"}))
        self.backlog = d / "backlog.json"

    def fake_sh(self, cmd, cwd=None, check=True, capture=True, env=None):
        result = super().fake_sh(cmd, cwd, check, capture, env)
        if "gh issue create" in self.calls[-1]:
            self.issue += 1
            return subprocess.CompletedProcess(cmd, 0, stdout=f"https://github.com/you/app/issues/{self.issue}\n", stderr="")
        return result

    def approve(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.forge.cmd_backlog(["approve", "demo"])

    def created(self):
        return [c for c in self.calls if "gh issue create" in c]

    def test_approve_makes_the_folder(self):
        self.assertFalse((self.tmp / "tickets").exists())
        self.approve()
        self.assertEqual(len(self.created()), 2)
        self.assertTrue((self.tmp / "tickets" / "41.md").is_file() and (self.tmp / "tickets" / "42.md").is_file())
        self.assertEqual([s["key"] for s in json.loads(self.backlog.read_text())["stories"]], ["41", "42"])

    def test_a_stop_before_the_ticket_file_keeps_the_created_key_and_a_rerun_refuses(self):
        (self.tmp / "tickets").mkdir()
        (self.tmp / "tickets" / "41.md").mkdir()   # the ticket file for the first new issue cannot be written
        with self.assertRaises(OSError):
            self.approve()
        self.assertEqual(len(self.created()), 1)
        self.assertEqual(json.loads(self.backlog.read_text())["stories"][0]["key"], "41")
        self.calls.clear()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                self.forge.cmd_backlog(["approve", "demo"])
        self.assertIn("S1", err.getvalue())
        self.assertEqual(self.created(), [])

    def test_a_folder_that_cannot_be_made_stops_before_any_issue_exists(self):
        (self.tmp / "tickets").write_text("a file where the folder should be")
        with self.assertRaises(SystemExit):
            self.approve()
        self.assertEqual(self.created(), [])
