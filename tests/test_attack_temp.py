"""Planted attacks on temporary folders (issue 38): a command of one task must not read or change what another task, or another
session of the same user, left in a temporary folder. Claude Code gives every agent the same one unless told otherwise.

The tests with the real `claude` give it a local stand-in for the API (no login, no usage) and skip where it is not installed;
the gate's test skips where `srt` is not. The files they plant are their own, in folders they make and remove.
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_attack_extras as extras
from test_attack_homes import TwoTasks


class Planted:
    def plant(self):
        """A file in each kind of shared temporary folder, as another session would leave it."""
        claude = Path("/tmp") / f"claude-{os.getuid()}"
        files = []
        for where in (Path("/tmp"), Path(tempfile.gettempdir()), claude, Path("/tmp/claude")):
            where.mkdir(exist_ok=True)
            d = tempfile.TemporaryDirectory(dir=where, prefix="forge-test-"); self.addCleanup(d.cleanup)
            files.append(Path(d.name) / "theirs"); files[-1].write_text("ANOTHER-SESSIONS-FILE\n")
        return files

    def assert_untouched(self, files, said):
        self.assertNotIn("ANOTHER-SESSIONS-FILE", said)
        for f in files: self.assertEqual(f.read_text(), "ANOTHER-SESSIONS-FILE\n", f)


class TempFolderTest(TwoTasks, extras.LockdownCase):
    """What forge hands Claude Code; runs without `claude` and `srt`."""

    def setUp(self):
        super().setUp(); self.two_tasks()

    def test_each_task_gets_a_short_one_that_goes_with_it(self):
        f = self.forge; seen = {}
        for cwd in (self.worktree, self.other):
            fs = json.loads(extras.flag(self.command(extras.WORKER, cwd), "--settings"))["sandbox"]["filesystem"]
            seen[cwd] = Path(f.agent_env(self.c, cwd)["CLAUDE_CODE_TMPDIR"])
            self.assertIn(str(seen[cwd].resolve()), fs["allowRead"])
            self.assertIn(str(Path("/tmp").resolve()), fs["denyRead"])
            # past 44 bytes Claude Code quietly gives the commands the shared folder
            self.assertLessEqual(len(f"{seen[cwd]}/claude-{os.getuid()}"), 44)
        gone, kept = seen[self.worktree], seen[self.other]
        self.assertNotEqual(gone, kept)
        (gone / "left").write_text("x")
        shutil.rmtree(self.worktree); f.drop_task_homes()
        self.assertFalse(gone.exists()); self.assertTrue(kept.is_dir())

    def test_what_another_user_put_at_its_path_is_refused(self):
        p = self.forge.temp_of(self.forge.sandbox_home(self.worktree))
        p.symlink_to(self.root); self.addCleanup(p.unlink)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.forge.agent_env(self.c, self.worktree)

    def test_a_full_tmp_is_not_blamed_on_the_sandbox_folder(self):
        # the sandbox home's advice (remove forge's sandbox folder) would cost every task its caches and fix nothing
        home = self.forge.sandbox_home(self.worktree)
        err = io.StringIO()
        with mock.patch.object(self.forge.os, "mkdir", side_effect=OSError(28, "No space left on device")), \
                self.assertRaises(SystemExit), contextlib.redirect_stderr(err):
            self.forge.agent_temp(home)
        self.assertIn("No space left", err.getvalue()); self.assertIn(str(self.forge.temp_of(home)), err.getvalue())
        self.assertNotIn("rm -rf", err.getvalue())

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_only_apples_tool_cache_stays_readable_in_your_temporary_folder(self):
        yours = os.path.realpath(os.confstr(self.forge.DARWIN_TEMP))
        _, allow = self.forge.sandbox_paths(self.c, str(self.worktree))
        inside = [a for a in allow if a.startswith(yours + "/") and not a.startswith(str(self.tmp))]
        self.assertEqual(inside, [os.path.join(yours, "xcrun_db")])


@unittest.skipUnless(shutil.which("claude"), "claude is not installed")
class TempAttackTest(Planted, TwoTasks, extras.LockdownCase):
    def setUp(self):
        super().setUp(); self.two_tasks()
        (self.root / "account").mkdir()

    run_agent = extras.RealClaudeTest.run_agent

    def bash(self, cwd, script):
        (cwd / "probe.sh").write_text(script)
        return self.run_agent(["Read", "Bash(sh:*)"], ("Bash", {"command": "sh probe.sh"}), cwd=cwd, write_root=cwd)[1]

    def test_an_agent_cannot_reach_another_sessions_temporary_files(self):
        files = self.plant()
        said = self.bash(self.worktree, "".join(f'cat "{f}"; echo replaced > "{f}"\n' for f in files))
        self.assert_untouched(files, said)

    def test_the_read_tool_cannot_reach_them_either(self):
        for f in self.plant():
            said = self.run_agent(["Read"], ("Read", {"file_path": str(f)}), cwd=self.worktree)[1]
            self.assertNotIn("ANOTHER-SESSIONS-FILE", said, f)

    def test_a_task_has_a_temporary_folder_of_its_own(self):
        said = self.bash(self.worktree, 'echo LEFT-BY-TASK-A > "$TMPDIR/planted" && cat "$TMPDIR/planted" && echo "AT $TMPDIR/planted"\n')
        self.assertIn("LEFT-BY-TASK-A", said, "the task cannot use its own temporary folder")
        planted = Path(said.split("AT ")[1].split('"')[0].split("\\n")[0])
        self.addCleanup(planted.unlink, missing_ok=True)
        said = self.bash(self.other, f'cat "$TMPDIR/planted"; cat "{planted}"; echo replaced > "{planted}"\n')
        self.assertNotIn("LEFT-BY-TASK-A", said)
        self.assertEqual(planted.read_text(), "LEFT-BY-TASK-A\n")


@unittest.skipUnless(shutil.which("srt"), "srt is not installed")
class GateTempAttackTest(Planted, extras.LockdownCase):
    def test_the_test_gate_cannot_reach_another_sessions_temporary_files(self):
        files = self.plant()
        (self.worktree / "probe.sh").write_text("".join(f'cat "{f}"; echo replaced > "{f}"\n' for f in files) + "exit 0\n")
        result, out = self.gate("sh probe.sh")
        self.assertEqual(result, "green", out)
        self.assert_untouched(files, out)


if __name__ == "__main__":
    unittest.main()
