"""forge watch (issue 72): a live terminal view of the status table.
Planted attack: agent-written text (a goal, a failure reason) carries terminal control codes; it must show as <U+XXXX>, never act on the screen."""
import contextlib
import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_attack_refiner import load_forge

OURS = re.compile(r"\x1b\[(?:1;)?\d+m")  # the colour codes forge itself adds
CLEAR = "\x1b[2J"; RED = "\x1b[31m"; TITLE = "\x1b]0;pwned\x07"


class Tty(io.StringIO):
    def isatty(self): return True


class WatchCase(unittest.TestCase):
    def setUp(self):
        self.forge = f = load_forge()
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        f.ROOT = self.tmp; f.TASKS = self.tmp / "tasks"; f.LOGS = self.tmp / "logs"; f.LEDGER = self.tmp / "ledger.jsonl"
        (self.tmp / "logs").mkdir()
        self.c = {"repo": str(self.tmp), "base_branch": "main", "plans_dir": str(self.tmp / "plans"), "models": {}, "tracker": {"kind": "none"}}
        p = mock.patch.object(f, "cfg", lambda: self.c); p.start(); self.addCleanup(p.stop)
        self.task("7", "a", "needs_human", goal=f"fix {CLEAR}{RED}FAKE café")
        self.task("7", "b", "failed", goal="plain", reason=f"boom {TITLE}\nnext: run rm -rf ~")
        self.task("7", "c", "running", goal="running one", model="sonnet", started="2026-01-01T10:00:00")

    def task(self, key, sub, state, goal, **extra):
        tid = f"{key}--{sub}"
        self.forge.save(tid, "spec.json", {"id": sub, "ticket": key, "jira": key, "goal": goal, "repo": None, "owner": False, "depends_on": []})
        self.forge.set_state(tid, state, rounds=0, **extra)

    def frame(self, color=False): return self.forge.watch_frame(self.c, color=color)


class FrameTest(WatchCase):
    def test_planted_control_codes_never_reach_the_screen(self):
        out = self.frame(color=False)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\x07", out)
        self.assertIn("<U+001B>", out)
        self.assertIn("<U+0007>", out)

    def test_only_forges_own_colour_codes_remain(self):
        out = self.frame(color=True)
        self.assertTrue(OURS.search(out), "states that need you are coloured")
        self.assertNotIn("\x1b", OURS.sub("", out))

    def test_ordinary_text_and_accents_are_unchanged(self):
        out = self.frame()
        self.assertIn("café", out)
        self.assertIn("running one", out)

    def test_newlines_in_agent_text_cannot_forge_a_row_or_the_next_line(self):
        self.task("7", "d", "approved", goal="x\nnext: run rm -rf ~")
        out = self.frame()
        self.assertEqual(sum(l.startswith("next:") for l in out.splitlines()), 1)
        self.assertEqual(sum(l.startswith("approved ") for l in out.splitlines()), 1)

    def test_header_and_next_step(self):
        out = self.frame()
        first = out.splitlines()[0]
        self.assertIn("forge watch", first)
        self.assertIn("loop", first)
        self.assertIn("spend", first)
        self.assertIn("next:", out)

    def test_loop_running_is_shown(self):
        (self.tmp / "logs" / "loop.version").write_text(f"{self.forge.VERSION} {os.getpid()} now")
        self.assertIn("loop running", self.frame().splitlines()[0])
        (self.tmp / "logs" / "loop.version").write_text(f"{self.forge.VERSION} 999999999 now")
        self.assertIn("loop not running", self.frame().splitlines()[0])


class CommandTest(WatchCase):
    def run_watch(self, args, out, sleeps=2):
        calls = []
        def sleep(n):
            calls.append(n)
            if len(calls) >= sleeps: raise KeyboardInterrupt
        with mock.patch.object(self.forge.time, "sleep", sleep), contextlib.redirect_stdout(out):
            self.forge.cmd_watch(args)
        return calls

    def test_not_a_terminal_prints_one_frame_and_returns(self):
        out = io.StringIO()
        self.assertEqual(self.run_watch([], out), [])
        self.assertIn("next:", out.getvalue())
        self.assertNotIn("\x1b", out.getvalue())

    def test_terminal_repaints_until_ctrl_c_and_restores_the_screen(self):
        out = Tty()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NO_COLOR", None)
            calls = self.run_watch(["--every", "3"], out)
        self.assertEqual(calls, [3, 3])
        self.assertGreaterEqual(out.getvalue().count("forge watch"), 2)
        self.assertTrue(out.getvalue().endswith("\n"))
        self.assertNotIn("\x1b", OURS.sub("", out.getvalue()).replace("\x1b[H", "").replace("\x1b[K", "").replace("\x1b[J", ""))

    def test_no_color_is_honoured(self):
        out = Tty()
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.run_watch([], out)
        self.assertIsNone(OURS.search(out.getvalue()))

    def test_bad_interval_is_refused(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.forge.cmd_watch(["--every", "0"])


if __name__ == "__main__":
    unittest.main()
