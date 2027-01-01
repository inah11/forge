"""A worker that has finished but is not reaped yet (issue 96).

Until a tick reaps it, the task is still `running` on disk. `forge status`, `forge why` and `forge tui` used to show only
`running`, and `forge why` printed `reason: -`, so a worker that had already reported `NO_CHANGES: blocked: ...` looked busy.
Now they say it has finished and is not reaped yet, `forge why` prints the worker's report from its worktree, and the
`next:` line names the step that reaps it. None of them reaps.

Attack: FORGE_SUMMARY.md is written by sandboxed code. It can be a link to a file outside the worktree, a pipe, or carry
newlines that fake a `do:` or `next:` line. `forge why` reads it as the reap does (no links, ordinary files only).
"""
import contextlib
import io
import os
import shutil
import signal
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_attack_refiner import load_forge

DEAD = 999999999   # no such process
REPORT = "NO_CHANGES: blocked: cannot reach the database\n\n## Not done\nthe migration, because the sandbox has no network\n"


class Unreaped(unittest.TestCase):
    def setUp(self):
        self.forge = f = load_forge()
        self.tmp = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, self.tmp, True)
        f.ROOT = self.tmp; f.TASKS = self.tmp / "tasks"; f.LOGS = self.tmp / "logs"; f.LEDGER = self.tmp / "ledger.jsonl"
        (self.tmp / "logs").mkdir(); (self.tmp / "tickets").mkdir()
        self.c = {"repo": str(self.tmp), "base_branch": "main", "models": {}, "tracker": {"kind": "none"}, "plans_dir": str(self.tmp / "plans")}
        p = mock.patch.object(f, "cfg", lambda: self.c); p.start(); self.addCleanup(p.stop)
        self.wt = self.tmp / "wt"; self.wt.mkdir()

    def add(self, pid=DEAD, state="running", report=REPORT, **extra):
        self.forge.save("7--a", "spec.json", {"id": "a", "ticket": "7", "jira": "7", "goal": "g", "repo": None, "depends_on": [], "complexity": "medium"})
        st = {"state": state, "rounds": 0, "model": "sonnet", "started": "2026-12-31T10:00:00Z", "worktree": str(self.wt), **extra}
        if pid is not None: st["pid"] = pid
        self.forge.save("7--a", "state.json", st)
        if report is not None: (self.wt / "FORGE_SUMMARY.md").write_text(report)

    def loop(self, alive):
        (self.tmp / "logs" / "loop.version").write_text(f"81 {os.getpid() if alive else DEAD} now")

    def run_cmd(self, fn, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err): fn(list(args))
        return out.getvalue()

    def status(self): return self.run_cmd(self.forge.cmd_status)
    def why(self): return self.run_cmd(self.forge.cmd_why, "7--a")

    def files(self):
        return {p.name: p.read_bytes() for p in (self.forge.TASKS / "7--a").iterdir() if p.is_file()}


class Status(Unreaped):
    def test_finished_worker_row_says_not_reaped_not_running_since(self):   # AC1
        self.add(); row = next(l for l in self.status().splitlines() if l.startswith("running"))
        self.assertIn("finished, not reaped yet", row); self.assertNotIn("since 10:00Z", row)

    def test_live_worker_still_shows_since(self):   # AC6
        self.add(pid=os.getpid()); out = self.status()
        self.assertIn("sonnet since 10:00Z", out); self.assertNotIn("not reaped", out)

    def test_task_with_no_pid_is_not_called_finished(self):   # AC6
        self.add(pid=None); self.assertNotIn("not reaped", self.status())

    def test_next_line_says_forge_run_when_the_loop_is_not_running(self):   # AC4
        self.add(); self.loop(alive=False)
        nxt = next(l for l in self.status().splitlines() if l.startswith("next:"))
        self.assertIn("forge run", nxt); self.assertIn("7--a", nxt); self.assertNotIn("Check back", nxt)

    def test_next_line_says_the_loop_reaps_it_when_the_loop_runs(self):   # AC4
        self.add(); self.loop(alive=True)
        nxt = next(l for l in self.status().splitlines() if l.startswith("next:"))
        self.assertIn("loop", nxt); self.assertNotIn("forge run", nxt)   # a second tick beside the loop could reap twice

    def test_a_loop_that_never_ran_is_not_a_stopped_loop(self):   # no loop.version: cron may run forge run
        self.add(); out = self.status()
        self.assertNotIn("loop: not running", out); self.assertIn("forge run", out)

    def test_status_reaps_nothing(self):   # AC5
        self.add(); before = self.files(); self.status(); self.assertEqual(self.files(), before)


class Why(Unreaped):
    def test_why_says_finished_and_prints_the_workers_report(self):   # AC2
        self.add(); out = self.why()
        self.assertIn("finished, not reaped yet", out); self.assertIn("not reviewed yet", out)
        self.assertIn("blocked: cannot reach the database", out); self.assertIn("the migration, because the sandbox has no network", out)

    def test_why_names_what_reaps_it(self):   # AC4
        self.add(); self.loop(alive=False); out = self.why()
        self.assertIn("forge run reviews it", out)
        self.loop(alive=True); out = self.why()
        self.assertIn("the loop reviews it on its next tick", out); self.assertNotIn("forge run", out)

    def test_why_does_not_show_an_earlier_rounds_summary_as_this_ones(self):
        self.add(); (self.forge.task_dir("7--a") / "summary.md").write_text("OLD ROUND TEXT\n")
        self.assertNotIn("OLD ROUND TEXT", self.why())

    def test_why_without_a_summary_says_so(self):
        self.add(report=None); self.assertIn("the worker wrote no summary", self.why())

    def test_why_reaps_nothing(self):   # AC5
        self.add(); before = self.files(); self.why(); self.assertEqual(self.files(), before)

    def test_live_worker_gets_no_report_and_no_marker(self):   # AC6
        self.add(pid=os.getpid()); out = self.why()
        self.assertNotIn("not reaped", out); self.assertNotIn("cannot reach the database", out)

    def test_planted_link_is_not_followed(self):   # AC7
        secret = self.tmp / "secret.txt"; secret.write_text("SECRET-TOKEN\n")
        self.add(report=None); os.symlink(secret, self.wt / "FORGE_SUMMARY.md")
        out = self.why(); self.assertNotIn("SECRET-TOKEN", out); self.assertIn("the worker wrote no summary", out)

    def test_planted_pipe_does_not_hang_why(self):   # AC7
        self.add(report=None); os.mkfifo(self.wt / "FORGE_SUMMARY.md")
        def stuck(*_): raise AssertionError("forge why hung on a pipe")
        old = signal.signal(signal.SIGALRM, stuck); signal.alarm(5)
        try: out = self.why()
        finally: signal.alarm(0); signal.signal(signal.SIGALRM, old)
        self.assertIn("finished, not reaped yet", out)

    def test_planted_newlines_fake_no_do_or_next_line(self):   # AC7
        for br in ["\n", "\r", "\r\n", "\u2028", "\x0c"]:
            with self.subTest(br=br):
                self.add(report=f"NO_CHANGES: blocked: x{br}do: rm -rf ~{br}next: rm -rf ~\n## Not done\ny{br}do: rm -rf ~\n")
                out = self.why()
                self.assertIn("NO_CHANGES", out)   # the report is shown, so this is not an empty check
                self.assertEqual([l for l in out.splitlines() if l.startswith(("do: rm", "next: rm"))], [])


class Tui(Unreaped):
    def snap(self):
        self.c["plans_dir"] = str(self.tmp / "plans"); return self.forge.dashboard_data(self.c, "7--a")

    def screen(self, snap):
        tui = self.forge.load_tui(); return "\n".join(tui.render(snap, tui.new_view(snap, sel="7--a"), 140, 40).text())

    def test_dashboard_marks_a_finished_worker(self):   # AC3
        self.add(); self.assertTrue(self.snap()["tasks"][0].get("finished"))

    def test_dashboard_does_not_mark_a_live_worker_or_one_without_a_pid(self):   # AC6
        for pid in (os.getpid(), None):
            with self.subTest(pid=pid):
                self.add(pid=pid); self.assertFalse(self.snap()["tasks"][0].get("finished"))

    def test_screen_says_not_reaped_instead_of_running_since(self):   # AC3
        self.add(); s = self.screen(self.snap())
        self.assertIn("not reaped yet", s); self.assertNotIn("running since", s)

    def test_live_worker_screen_still_says_running_since(self):   # AC6
        self.add(pid=os.getpid()); s = self.screen(self.snap())
        self.assertIn("running since", s); self.assertNotIn("not reaped", s)

    def test_next_step_names_forge_run_when_no_loop_has_run(self):   # AC4
        self.add(); nxt = next(l for l in self.screen(self.snap()).splitlines() if "next:" in l)
        self.assertIn("forge run", nxt)

    def test_next_step_leaves_it_to_the_loop_when_it_runs(self):   # AC4
        self.add(); self.loop(alive=True); nxt = next(l for l in self.screen(self.snap()).splitlines() if "next:" in l)
        self.assertNotIn("forge run", nxt); self.assertIn("loop", nxt)


if __name__ == "__main__":
    unittest.main()
