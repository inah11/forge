"""What forge does outside the sandbox around the sandboxed runs: the tools it starts for you, which repo a folder belongs to,
which instructions agents get, and what it writes into the sandbox home while sandboxed code is running."""
import contextlib
import io
import json
import os
import signal
import socket
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_attack_escape import git, quiet
from test_attack_sandbox import SandboxCase


class EditorTest(SandboxCase):
    """The editor `forge review --open` starts is yours: your own commits from that window must run your git hooks."""

    def test_the_editor_gets_your_git_not_forges(self):
        f = self.forge; f.TASKS = self.root / "tasks"; tid = "7--api"
        f.save(tid, "spec.json", {"id": tid, "goal": "g"}); f.save(tid, "state.json", {"state": "needs_human", "worktree": str(self.worktree)})
        (f.task_dir(tid) / "summary.md").write_text("s"); (f.task_dir(tid) / "patch.diff").write_text("")
        self.c["editor"] = "true"
        f.harden_git(self.c)
        with mock.patch.object(f.subprocess, "Popen") as popen:
            quiet(f.cmd_review, [tid, "--open", "--no-prompt"])
        env = popen.call_args.kwargs["env"]
        self.assertNotIn("core.hooksPath", env.values()); self.assertNotIn("FORGE_GIT_CONFIG_BASE", env)


class NestedRepoTest(SandboxCase):
    def setUp(self):
        super().setUp()
        self.lib = self.repo / "lib"; self.lib.mkdir()
        git(self.lib, "init", "-q", "-b", "main")
        for repo, rule in ((self.lib, "LIB-RULE"), (self.repo, "APP-RULE")):
            (repo / "CLAUDE.md").write_text(rule + "\n"); git(repo, "add", "CLAUDE.md"); git(repo, "commit", "-q", "-m", "rules")
        self.c["repos"] = {"app": str(self.repo), "lib": str(self.lib)}

    def test_a_folder_belongs_to_the_innermost_mapped_repo(self):
        self.assertEqual(self.forge.checkout_of(self.c, str(self.lib)), (self.lib, self.lib / ".git"))
        self.assertIn(str(self.lib / ".git"), self.forge.sandbox_paths(self.c, str(self.lib))[1])
        text = self.forge.project_instructions(self.c, str(self.lib))
        self.assertIn("LIB-RULE", text); self.assertNotIn("APP-RULE", text)
        self.assertIn("APP-RULE", self.forge.project_instructions(self.c, str(self.repo)))
        self.assertIn("APP-RULE", self.forge.project_instructions(self.c, str(self.worktree)))


class InstructionOrderTest(SandboxCase):
    def commit(self, files):
        for name, text in files.items():
            p = self.repo / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "docs")

    def test_the_root_file_comes_first_then_rules_then_shallower_folders(self):
        self.commit({"CLAUDE.md": "ROOT\n", ".claude/rules/style.md": "RULE\n", "z/CLAUDE.md": "SHALLOW\n", "a/b/c/CLAUDE.md": "DEEP\n"})
        text = self.forge.project_instructions(self.c, str(self.repo))
        order = [text.index(w) for w in ("ROOT", "RULE", "SHALLOW", "DEEP")]
        self.assertEqual(order, sorted(order))

    def test_the_root_file_is_never_crowded_out(self):
        files = {f"A{i:03}/CLAUDE.md": "x" * 3000 for i in range(60)}
        files.update({".claude/rules/big.md": "y" * 90_000, "CLAUDE.md": "ROOT-RULE\n" + "z" * 20_000})
        self.commit(files)
        self.assertIn("ROOT-RULE", self.forge.project_instructions(self.c, str(self.repo)))


class SpecialFileCopyTest(SandboxCase):
    """A tool can leave a pipe or a socket in a folder you copy into the sandbox home."""

    def test_pipes_and_sockets_in_a_source_are_left_out(self):
        signal.signal(signal.SIGALRM, lambda *a: (_ for _ in ()).throw(AssertionError("forge hung on a pipe")))
        signal.alarm(20); self.addCleanup(signal.alarm, 0)
        src = self.tmp / "src"; (src / "d").mkdir(parents=True); (src / "d" / "file").write_text("real")
        os.mkfifo(src / "d" / "pipe")
        s = socket.socket(socket.AF_UNIX); self.addCleanup(s.close)
        here = os.getcwd(); os.chdir(src / "d")
        try: s.bind("sock")
        finally: os.chdir(here)
        os.mkfifo(self.tmp / "lone-pipe")
        self.c["sandbox"] = {"copy": {str(src): "copied", str(self.tmp / "lone-pipe"): "lone"}}
        home = self.forge.sandbox_home()
        for _ in range(2):
            self.forge.fill_sandbox_home(self.c)
        self.assertEqual((home / "copied" / "d" / "file").read_text(), "real")
        for name in ("copied/d/pipe", "copied/d/sock", "lone"):
            self.assertFalse((home / name).exists(), name)


class RacedWriteTest(SandboxCase):
    """Agent code that is running while forge writes into the shared home."""

    def setUp(self):
        super().setUp()
        self.c["sandbox"] = {"files": {"gradle/gradle.properties": "daemon=false"}}
        self.target = self.forge.sandbox_home() / "gradle" / "gradle.properties"

    def fill(self, times):
        real, planted = os.replace, []

        def racing(src, dst, *a, **k):
            if dst == "gradle.properties" and len(planted) < times:
                planted.append(1); self.target.unlink(missing_ok=True); (self.target / "x").mkdir(parents=True, exist_ok=True)
            return real(src, dst, *a, **k)

        with mock.patch.object(os, "replace", racing):
            self.forge.fill_sandbox_home(self.c)

    def test_a_folder_that_appears_once_does_not_cost_the_file(self):
        self.fill(1)
        self.assertEqual(self.target.read_text(), "daemon=false")

    def test_one_that_keeps_appearing_stops_forge_aloud(self):
        err = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(err):
            self.fill(1000)
        self.assertIn("gradle.properties", err.getvalue())


if __name__ == "__main__":
    unittest.main()
