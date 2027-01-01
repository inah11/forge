"""forge approve and forge reject with a task id that does not exist (issue 110).

A typo in the id made `forge approve` raise TypeError (it read `st["state"]` of a missing state.json) and `forge reject` raise
FileNotFoundError (it wrote feedback.md into a folder that is not there). `forge review`, `why`, `rm` and `owner run` already stop
with "forge: no task <id>". A task exists only when both tasks/<id>/spec.json and state.json do (the check forge review makes).
Nothing may run or be written before that check: no subprocess, no file under tasks/.
"""
import contextlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_attack_refiner import load_forge

ID = "nope--x"
WHY = f"no task {ID} (forge status lists them)"
APPROVES = [[], ["-m", "msg"], ["--pr"], ["--merge"], ["--merged"], ["--pr-url", "https://github.com/o/r/pull/1"]]
REJECTS = [["--tag", "env", "r"], ["--tag", "defect", "r"], ["--tag", "spec", "r"], ["--tag", "env", "--repo", "srv", "r"]]


class UnknownTask(unittest.TestCase):
    def setUp(self):
        self.forge = f = load_forge()
        self.tmp = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, self.tmp, True)
        f.ROOT = self.tmp; f.TASKS = self.tmp / "tasks"; f.LOGS = self.tmp / "logs"; f.LEDGER = self.tmp / "ledger.jsonl"; (self.tmp / "logs").mkdir()
        self.c = {"repo": str(self.tmp), "base_branch": "main", "models": {}, "repos": {"srv": str(self.tmp)}, "tracker": {"kind": "none"}}
        self.ran = []   # every command forge tried to run
        def ran(*a, **k): self.ran.append(a[0] if a else k); raise AssertionError(f"forge ran {self.ran[-1]!r} for a task that does not exist")
        for p in (mock.patch.object(f, "cfg", lambda: self.c), mock.patch.object(f.subprocess, "run", ran),
                  mock.patch.object(f.subprocess, "Popen", ran), mock.patch.object(f, "sh", ran)):
            p.start(); self.addCleanup(p.stop)

    def stops(self, fn, *args):
        """Run a command; return what it said on stderr. It must stop with SystemExit 1, not crash."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as caught: fn(list(args))
        self.assertEqual(caught.exception.code, 1); return err.getvalue()

    def add(self, spec=True, state=True, name=ID, **st):
        if spec: self.forge.save(name, "spec.json", {"id": "x", "ticket": "nope", "goal": "g", "repo": None, "depends_on": []})
        if state: self.forge.save(name, "state.json", {"state": "needs_human", "rounds": 0, **st})

    def tasks_files(self):
        return sorted(str(p.relative_to(self.tmp)) for p in self.forge.TASKS.rglob("*")) if self.forge.TASKS.exists() else []


class Approve(UnknownTask):
    def test_unknown_id_stops_whatever_the_flags(self):   # AC1
        for extra in APPROVES:
            with self.subTest(args=extra):
                self.assertIn(f"forge: {WHY}", self.stops(self.forge.cmd_approve, ID, *extra))

    def test_nothing_runs_and_nothing_is_written(self):   # AC3
        for extra in APPROVES:
            with self.subTest(args=extra), contextlib.suppress(AssertionError, SystemExit, TypeError), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.forge.cmd_approve([ID, *extra])
        self.assertEqual(self.ran, []); self.assertEqual(self.tasks_files(), [])

    def test_a_folder_with_only_one_of_the_two_files_is_not_a_task(self):   # AC4
        for has_spec, has_state in ((True, False), (False, True)):
            with self.subTest(spec=has_spec, state=has_state):
                shutil.rmtree(self.forge.TASKS, True); self.add(spec=has_spec, state=has_state)
                self.assertIn(f"forge: {WHY}", self.stops(self.forge.cmd_approve, ID))
        self.assertEqual(self.ran, [])

    def test_a_real_task_is_unaffected(self):   # AC4
        self.add(state=True); self.forge.set_state(ID, "approved")
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.forge.cmd_approve([ID, "--merged"])
        self.assertIn(f"{ID} marked merged", out.getvalue()); self.assertTrue(self.forge.load(ID, "state.json")["merged"])


class Reject(UnknownTask):
    def test_unknown_id_stops_whatever_the_tag_and_repo(self):   # AC2
        for extra in REJECTS:
            with self.subTest(args=extra):
                self.assertIn(f"forge: {WHY}", self.stops(self.forge.cmd_reject, ID, *extra))

    def test_no_task_folder_is_made(self):   # AC2, AC3
        for extra in REJECTS:
            with self.subTest(args=extra), contextlib.suppress(AssertionError, SystemExit, OSError), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.forge.cmd_reject([ID, *extra])
        self.assertEqual(self.ran, []); self.assertEqual(self.tasks_files(), []); self.assertFalse((self.forge.TASKS / ID).exists())

    def test_a_folder_with_only_one_of_the_two_files_is_not_a_task(self):   # AC4
        for has_spec, has_state in ((True, False), (False, True)):
            with self.subTest(spec=has_spec, state=has_state):
                shutil.rmtree(self.forge.TASKS, True); self.add(spec=has_spec, state=has_state)
                before = self.tasks_files()
                self.assertIn(f"forge: {WHY}", self.stops(self.forge.cmd_reject, ID, "--tag", "env", "r"))
                self.assertEqual(self.tasks_files(), before)   # no feedback.md written

    def test_bad_usage_and_bad_tag_still_say_so_first(self):   # AC4: the usage checks come before the task check
        self.assertIn("usage: forge reject", self.stops(self.forge.cmd_reject, ID))
        self.assertIn("tag must be one of", self.stops(self.forge.cmd_reject, ID, "--tag", "nope", "r"))

    def test_a_real_task_is_unaffected(self):   # AC4
        self.add(state=True); out = io.StringIO()
        with contextlib.redirect_stdout(out): self.forge.cmd_reject([ID, "--tag", "env", "try again"])
        self.assertIn(f"{ID} queued again", out.getvalue())
        self.assertEqual(self.forge.load(ID, "state.json")["state"], "queued")
        self.assertIn("try again", (self.forge.task_dir(ID) / "feedback.md").read_text())


if __name__ == "__main__":
    unittest.main()
