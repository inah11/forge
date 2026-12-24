"""The macOS per-user folder (issue 42). On macOS every user has one folder under /var/folders/<x>/<y>/ with four folders in it: T
(temporary files, closed since issue 38), C (caches of every app), 0 (per-user data of system services) and X (code-signing
clones). Sandboxed code, agents' commands and the test gate, must not list or read what other applications keep in C, 0 and X,
and Apple's command line tools (git, python3, xcrun, clang), which read a little there, must still run without errors.

The tests with the real `claude` give it a local stand-in for the API (no login, no usage) and skip where it is not installed; the
gate's tests skip where `srt` is not. The files they plant are their own, in folders they make and remove.
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import test_attack_extras as extras
from test_attack_homes import TwoTasks

DARWIN_USER = 65536   # confstr _CS_DARWIN_USER_DIR: <per-user folder>/0/
SECRET = "ANOTHER-APPS-CACHE-FILE"


def user_folder():
    """/var/folders/<x>/<y>, the folder that holds 0, C, T and X."""
    return Path(os.path.realpath(os.path.dirname(os.confstr(DARWIN_USER).rstrip("/"))))


class Planted:
    def plant(self):
        """A file in each of the per-user folders that exist, as another application would leave it: (folder name, file)."""
        files = []
        for name in ("C", "0", "X"):
            where = user_folder() / name
            if not where.is_dir(): continue
            d = tempfile.TemporaryDirectory(dir=where, prefix="forge-test-"); self.addCleanup(d.cleanup)
            files.append(Path(d.name) / "theirs"); files[-1].write_text(SECRET + "\n")
        self.assertTrue(files, f"no C, 0 or X folder under {user_folder()}")
        return files

    def probe(self, files):
        """A shell script that lists each folder and reads and overwrites each planted file. Its errors are dropped: they name the path
        it was given, which is not a listing."""
        return "".join(f'(ls -la "{f.parent.parent}"; ls "{f.parent}"; cat "{f}"; echo replaced > "{f}") 2>/dev/null\n' for f in files)

    def assert_untouched(self, files, said):
        self.assertNotIn(SECRET, said)
        for f in files:
            self.assertNotIn(f.parent.name, said, f"the planted folder {f.parent.name} was listed")
            self.assertEqual(f.read_text(), SECRET + "\n", f)


@unittest.skipUnless(sys.platform == "darwin", "macOS only")
class UserFolderTest(extras.LockdownCase):
    """What forge hands over; runs without `claude` and `srt`."""

    def test_the_whole_per_user_folder_is_unreadable(self):
        deny, _ = self.forge.sandbox_paths(self.c, str(self.worktree))
        self.assertIn(str(user_folder()), deny)

    def test_only_apples_tool_cache_is_opened_again_inside_it(self):
        _, allow = self.forge.sandbox_paths(self.c, str(self.worktree))
        inside = [a for a in allow if a.startswith(str(user_folder()) + "/") and not a.startswith(str(self.tmp))]   # the test's own folders live there too
        self.assertEqual(inside, [os.path.join(os.path.realpath(os.confstr(self.forge.DARWIN_TEMP)), "xcrun_db")])


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("srt"), "macOS with srt only")
class GateUserFolderTest(Planted, extras.LockdownCase):
    def test_the_test_gate_cannot_reach_other_apps_files(self):
        files = self.plant()
        (self.worktree / "probe.sh").write_text(self.probe(files) + "exit 0\n")
        result, out = self.gate("sh probe.sh")
        self.assertEqual(result, "green", out)
        self.assert_untouched(files, out)

    def test_apples_command_line_tools_still_run_without_errors(self):
        self.forge.warm_tool_cache = self.real_warm_tool_cache   # the real thing: forge fills the cache, then the sandbox only reads it
        (self.worktree / "hello.c").write_text("int main(void) { return 0; }\n")
        steps = ("/usr/bin/git --version", "/usr/bin/python3 -c 'print(1)'", "xcrun --find clang",
                 'clang -o "$TMPDIR/hello" hello.c && "$TMPDIR/hello"')
        (self.worktree / "tools.sh").write_text("".join(f'echo "== {s.replace(chr(34), "")}"; {s} 2>&1; echo "rc=$?"\n' for s in steps) + "exit 0\n")
        result, out = self.gate("sh tools.sh")
        self.assertEqual(result, "green", out)
        self.assertEqual(out.count("rc=0"), len(steps), out)
        for word in ("error", "not permitted", "denied", "xcrun:"):
            self.assertNotIn(word, out.lower(), out)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("claude"), "macOS with claude only")
class AgentUserFolderTest(Planted, TwoTasks, extras.LockdownCase):
    def setUp(self):
        super().setUp(); self.two_tasks()
        (self.root / "account").mkdir()

    run_agent = extras.RealClaudeTest.run_agent

    def test_an_agent_cannot_reach_other_apps_files(self):
        files = self.plant()
        (self.worktree / "probe.sh").write_text(self.probe(files))
        said = self.run_agent(["Read", "Bash(sh:*)"], ("Bash", {"command": "sh probe.sh"}), cwd=self.worktree, write_root=self.worktree)[1]
        self.assert_untouched(files, said)

    def test_the_read_tool_cannot_reach_them_either(self):
        for f in self.plant():
            said = self.run_agent(["Read"], ("Read", {"file_path": str(f)}), cwd=self.worktree)[1]
            self.assertNotIn(SECRET, said, f)


if __name__ == "__main__":
    unittest.main()
