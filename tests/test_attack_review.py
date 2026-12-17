"""What sandboxed code can plant so that forge, outside the sandbox, runs its code or shows you less than the whole change.

Found in the fifth code review of the sandbox. All three attacks start from files a worker or a test script can write in a
worktree (or, at ticket close, in the main checkout).
"""
import contextlib
import io
import os
import shutil
import signal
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
        f.save(tid, "state.json", {"state": "approved", "merged": True, "worktree": str(self.worktree)})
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


class RefusedRoundTest(ReviewCase):
    """A round forge refuses was never reviewed: nothing from an earlier round may be shown for it or approved as it."""

    def earlier_round(self):
        d = self.forge.task_dir(self.tid)
        (d / "summary.md").write_text("OLD-SUMMARY"); (d / "patch.diff").write_text("+OLD-DIFF\n")
        self.forge.save(self.tid, "review.json", {"verdict": "APPROVE", "risk": "low", "summary_for_human": "OLD-VERDICT", "findings": []})

    def review(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.forge.cmd_review([self.tid, "--no-prompt", "--diff", *args])
        return out.getvalue()

    def refuses_to_approve(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            self.forge.cmd_approve([self.tid, "-m", "m"])
        return err.getvalue()

    def test_review_shows_the_reason_not_the_earlier_round(self):
        self.earlier_round(); plant_nested_repo(self.worktree, self.marker); self.reap()
        out = self.review()
        for old in ("OLD-SUMMARY", "OLD-DIFF", "OLD-VERDICT", "APPROVE"): self.assertNotIn(old, out)
        self.assertIn("evil", out)

    def test_a_refused_first_round_can_still_be_reviewed(self):
        plant_nested_repo(self.worktree, self.marker); self.reap()
        self.assertIn("evil", self.review())

    def test_removing_the_folder_does_not_make_the_unseen_round_approvable(self):
        self.earlier_round(); (self.worktree / "unseen.py").write_text("print('never shown')\n")
        plant_nested_repo(self.worktree, self.marker); self.reap()
        shutil.rmtree(self.worktree / "evil")
        self.assertIn("reject", self.refuses_to_approve())
        self.assertEqual(git(self.worktree, "diff", "--cached", "--name-only"), "", "approve staged it")

    def test_a_repo_the_test_run_plants_leaves_the_round_unapprovable_too(self):
        def gate(cmd, cwd): plant_nested_repo(self.worktree, self.marker); return "green", ""
        (self.worktree / "new.py").write_text("print(1)\n"); self.earlier_round()
        self.reap(gate)
        self.assertNotIn("OLD-VERDICT", self.review())
        shutil.rmtree(self.worktree / "evil")
        self.refuses_to_approve()

    def test_a_later_round_that_runs_clears_it(self):
        plant_nested_repo(self.worktree, self.marker); self.reap()
        shutil.rmtree(self.worktree / "evil"); (self.worktree / "new.py").write_text("print(1)\n")
        self.reap()
        self.assertFalse(self.state().get("unseen"))
        self.assertIn("print(1)", self.patch())


class TerminalTest(ReviewCase):
    """A worker's text printed to your terminal: control codes could erase or conceal the lines you are reviewing."""
    HIDE = "\x1b[2K\x1b[1A\x1b[8m"

    def setUp(self):
        super().setUp()
        d = self.forge.task_dir(self.tid)
        (d / "patch.diff").write_text(f"+evil(){self.HIDE}\n+plain line ✓\n"); (d / "summary.md").write_text(f"did it{self.HIDE}")
        self.forge.save(self.tid, "review.json", {"verdict": "APPROVE", "risk": "low", "summary_for_human": f"ok{self.HIDE}",
                                                  "findings": [{"severity": "low", "file": f"a{self.HIDE}", "line": 1, "issue": f"i{self.HIDE}"}]})
        self.forge.set_state(self.tid, "needs_human")

    def check(self, out):
        self.assertNotIn("\x1b", out)
        self.assertIn("evil()<U+001B>", out); self.assertIn("+plain line ✓", out)

    def test_review_with_diff_shows_control_codes(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.forge.cmd_review([self.tid, "--no-prompt", "-d"])
        self.check(out.getvalue())

    def test_the_d_key_shows_control_codes(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch("builtins.input", mock.Mock(side_effect=["d", "q"])):
            self.forge.review_prompt(self.tid, self.forge.task_dir(self.tid) / "patch.diff", [])
        self.check(out.getvalue())


RUNNER = """
import signal, sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
loader = SourceFileLoader("forge_cli", sys.argv[1]); f = module_from_spec(spec_from_loader("forge_cli", loader)); loader.exec_module(f)
if sys.argv[3] == "nohup": signal.signal(signal.SIGHUP, signal.SIG_IGN)
try: f.run_srt(["/bin/sh", "-c", "sleep 20 >/dev/null 2>&1 & echo $! > " + sys.argv[2] + "; wait"])
finally: open(sys.argv[2] + ".cleaned", "w").write("yes")
"""


class StopForgeTest(ReviewCase):
    """The run has its own session, so closing the terminal or `kill` reaches forge only: forge must stop the run itself."""

    def start(self, mode="plain"):
        forge = Path(__file__).resolve().parent.parent / "bin" / "forge"
        pidfile = self.tmp / "pid"
        p = subprocess.Popen([sys.executable, "-c", RUNNER, str(forge), str(pidfile), mode], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait); self.addCleanup(p.kill)
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text().strip(): break
            time.sleep(0.1)
        child = int(pidfile.read_text())

        def stop_child():
            with contextlib.suppress(ProcessLookupError): os.kill(child, signal.SIGKILL)
        self.addCleanup(stop_child)
        return p, child, pidfile

    def gone(self, pid):
        for _ in range(30):
            try: os.kill(pid, 0)
            except ProcessLookupError: return True
            time.sleep(0.1)
        return False

    def test_kill_and_a_closed_terminal_stop_the_run_and_forge_cleans_up(self):
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal.Signals(sig).name):
                (self.tmp / "pid").unlink(missing_ok=True); (self.tmp / "pid.cleaned").unlink(missing_ok=True)
                p, child, pidfile = self.start()
                p.send_signal(sig); p.wait(timeout=10)
                self.assertTrue(self.gone(child), "the run kept going after forge was stopped")
                self.assertTrue(Path(str(pidfile) + ".cleaned").exists(), "forge's own cleanup did not run")

    def test_nohup_still_ignores_a_closed_terminal(self):
        p, child, _ = self.start("nohup")
        p.send_signal(signal.SIGHUP); time.sleep(0.5)
        self.assertIsNone(p.poll()); self.assertFalse(self.gone(child))


class GitFailureTest(ReviewCase):
    """If git cannot answer, forge must stop, not read that as "nothing there"."""

    def break_git(self):
        (self.worktree / ".git").write_text("gitdir: /nowhere\n")

    def test_the_nested_repo_check_does_not_pass_when_git_fails(self):
        self.break_git()
        with self.assertRaises(RuntimeError): self.forge.nested_repos(self.worktree)

    def test_a_failing_diff_is_not_reported_as_no_changes(self):
        real = subprocess.run   # only git's diff of tracked files fails; everything else answers

        def run(cmd, *a, **k):
            if isinstance(cmd, list) and cmd[:2] == ["git", "diff"] and "--no-index" not in cmd:
                return subprocess.CompletedProcess(cmd, 128, "", "fatal: index file corrupt")
            return real(cmd, *a, **k)

        with mock.patch.object(self.forge.subprocess, "run", run), self.assertRaisesRegex(RuntimeError, "index file corrupt"):
            self.reap()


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
