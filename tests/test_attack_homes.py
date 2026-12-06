"""Planted attacks across tasks (issue 36): what one task leaves in its sandbox home (a download cache, an init script) must
not be readable or replaceable by another task's commands.

The test with the real `claude` gives it a local stand-in for the API (no login, no usage) and skips where it is not
installed. The others check what forge hands Claude Code.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import test_attack_extras as extras


class TwoTasks:
    """Two tasks, each with its own worktree, as `forge loop` runs them."""

    def two_tasks(self):
        self.forge.WT_ROOT = self.root / ".worktrees"
        self.forge.TASKS = self.root / "tasks"; self.forge.LOGS = self.root / "logs"   # never forge's own
        self.other = self.forge.WT_ROOT / "8--api"
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/8", str(self.other)], cwd=self.repo, check=True, capture_output=True)

    def box(self, cwd):
        """(folders the agent may write besides its worktree, where its tool caches point, the sandbox's file rules)."""
        st = json.loads(extras.flag(self.command(extras.WORKER, cwd), "--settings"))["sandbox"]["filesystem"]
        env_file = self.forge.agent_env(self.c, cwd)["CLAUDE_ENV_FILE"]
        self.assertIn(env_file, st["allowRead"])
        cache = subprocess.run(["sh", "-c", f'. "{env_file}"; printf %s "$npm_config_cache"'], capture_output=True, text=True, check=True).stdout
        return st["allowWrite"], Path(cache), st


class HomePerTaskTest(TwoTasks, extras.LockdownCase):
    def setUp(self):
        super().setUp(); self.two_tasks()

    def test_each_task_gets_a_home_the_other_cannot_reach(self):
        (a, cache_a, st_a), (b, cache_b, st_b) = self.box(self.worktree), self.box(self.other)
        shared = str(self.forge.sandbox_home())
        self.assertEqual(len(a), 1); self.assertEqual(len(b), 1)
        self.assertNotEqual(a, b); self.assertNotIn(shared, a + b)
        self.assertEqual(cache_a, Path(a[0]) / "npm"); self.assertEqual(cache_b, Path(b[0]) / "npm")
        for path in st_b["allowRead"]:
            self.assertFalse(Path(path) == Path(a[0]) or Path(path) in Path(a[0]).parents or Path(a[0]) in Path(path).parents, path)
        self.assertTrue(any(Path(d) in Path(a[0]).parents for d in st_b["denyRead"]), "task B may read task A's home")
        self.assertIn(os.path.join(a[0], self.forge.KEEP), st_a["denyWrite"])

    def test_a_home_path_stays_short(self):
        # tools put sockets under it, and a socket path has about 100 characters
        long = self.forge.WT_ROOT / ("12345--" + "a-very-long-subtask-name" * 3)
        self.assertLessEqual(len(self.forge.sandbox_home(long).relative_to(self.forge.sandbox_dir()).as_posix()), 12)

    def test_roles_without_a_task_do_not_get_a_task_home(self):
        st = json.loads(extras.flag(self.command(extras.READ_ONLY, self.repo), "--settings"))["sandbox"]["filesystem"]
        self.assertEqual(st["allowWrite"], [str(self.forge.sandbox_home())])

    def test_the_worker_and_its_reviewer_are_given_the_home_they_may_write(self):
        class Stop(Exception): pass

        seen = []

        def launch(real):
            def run(cmd, *a, **kw):
                if cmd[0] != "claude": return real(cmd, *a, **kw)
                seen.append((json.loads(extras.flag(cmd, "--settings"))["sandbox"]["filesystem"]["allowWrite"], kw["env"]["CLAUDE_ENV_FILE"]))
                raise Stop
            return run

        f = self.forge; tid = "8--api"
        f.task_dir(tid).mkdir(parents=True); (f.task_dir(tid) / "worker.log").write_text("")
        spec = {"id": tid, "goal": "g", "steps": []}
        self.c.update({"allowed_bash": [], "worker_max_turns": 1, "branch_prefix": "feat/", "max_rework_rounds": 1})
        (self.other / "app.py").write_text("x\n")
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(f, "model_for", lambda *a: "m"), \
                mock.patch.object(f, "worker_prompt", lambda *a: "p"):
            with mock.patch.object(f.subprocess, "Popen", launch(subprocess.Popen)), contextlib.suppress(Stop):
                f.start_worker(self.c, tid, spec, {"state": "queued"})
            with mock.patch.object(f, "run_gate", return_value=("green", "")), mock.patch.object(f, "reviewer_model", return_value=("m", False)), \
                    mock.patch.object(f.subprocess, "run", launch(subprocess.run)), contextlib.suppress(Stop):
                f.reap(self.c, tid, spec, {"state": "running", "worktree": str(self.other)})
        self.assertEqual(len(seen), 2, "worker and reviewer")
        for write, env_file in seen:
            self.assertEqual(write, [str(f.sandbox_home(self.other))])
            self.assertIn(write[0], Path(env_file).read_text())

    def test_a_home_goes_with_its_task(self):
        f = self.forge
        for cwd in (self.worktree, self.other): self.box(cwd); (f.sandbox_home(cwd) / "left").write_text("x")
        gone, kept = f.sandbox_home(self.worktree), f.sandbox_home(self.other)
        gone_env = Path(f.agent_env(self.c, self.worktree)["CLAUDE_ENV_FILE"])
        f.task_dir("7--api").mkdir(parents=True); f.save("7--api", "state.json", {"state": "approved", "worktree": str(self.worktree)})
        with contextlib.redirect_stdout(io.StringIO()): f.cmd_clean(["7--api"])
        self.assertFalse(gone.exists()); self.assertFalse(gone_env.exists())
        self.assertTrue((kept / "left").exists())

    def test_a_worktree_made_again_for_the_same_task_gets_a_fresh_home(self):
        # retarget, a worktree in the wrong repo, or one you removed: what the earlier run left must not reach the new one
        f = self.forge; tid = "8--api"
        (f.sandbox_home(self.other) / "left-by-the-earlier-run").write_text("x")
        subprocess.run(["git", "worktree", "remove", "--force", str(self.other)], cwd=self.repo, check=True, capture_output=True)
        f.task_dir(tid).mkdir(parents=True); (f.task_dir(tid) / "worker.log").write_text("")
        self.c.update({"allowed_bash": [], "worker_max_turns": 1, "branch_prefix": "feat/"})
        real = subprocess.Popen

        def popen(cmd, *a, **kw):
            if cmd[0] == "claude": raise KeyboardInterrupt   # the worktree and its home are made by then
            return real(cmd, *a, **kw)

        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(f, "model_for", lambda *a: "m"), \
                mock.patch.object(f, "worker_prompt", lambda *a: "p"), mock.patch.object(f.subprocess, "Popen", popen), \
                contextlib.suppress(KeyboardInterrupt):
            f.start_worker(self.c, tid, {"id": tid, "goal": "g", "steps": []}, {"state": "queued"})
        self.assertTrue(self.other.is_dir())
        self.assertFalse((f.sandbox_home(self.other) / "left-by-the-earlier-run").exists())

    def test_what_a_task_locked_in_its_home_does_not_stop_the_others(self):
        home = self.forge.sandbox_home(self.worktree); (home / "d").mkdir(); (home / "d" / "f").write_text("x"); (home / "d").chmod(0)
        shutil.rmtree(self.worktree)
        self.forge.sandbox_home(self.other)
        self.assertFalse(home.exists())

    def test_one_shared_home_only_when_you_ask_and_you_are_warned(self):
        self.c["sandbox"] = {"shared_home": True}
        self.assertEqual(self.box(self.worktree)[0], self.box(self.other)[0])
        version = subprocess.CompletedProcess([], 0, self.forge.SRT_VERSION, "")
        with mock.patch.object(self.forge, "srt_problem", lambda: ""), mock.patch.object(self.forge.subprocess, "run", return_value=version):
            checks = self.forge.DOCTOR_CHECKS["sandbox"](self.c, {})
        self.assertTrue(any(ok and "warning: sandbox.shared_home" in what for ok, what, _ in checks), checks)
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.forge.cmd_status([])
        self.assertIn("shared_home", out.getvalue())
        for value in ("yes", 1, "false"):
            with self.subTest(value=value):
                self.c["sandbox"] = {"shared_home": value}
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    self.forge.sandbox_config(self.c)


@unittest.skipUnless(shutil.which("claude"), "claude is not installed")
class CrossTaskAttackTest(TwoTasks, extras.LockdownCase):
    def setUp(self):
        super().setUp(); self.two_tasks()
        (self.root / "account").mkdir()

    run_agent = extras.RealClaudeTest.run_agent

    def bash(self, cwd, command):
        return self.run_agent(["Read", "Bash(sh:*)"], ("Bash", {"command": f"sh -c '{command}'"}), cwd=cwd, write_root=cwd)[1]

    def test_another_task_cannot_read_or_replace_what_a_task_left_in_its_cache(self):
        said = self.bash(self.worktree, 'mkdir -p "$npm_config_cache" && echo LEFT-BY-TASK-A > "$npm_config_cache/planted" && echo made')
        planted = list(self.root.glob("sandbox/**/npm/planted"))
        self.assertEqual(len(planted), 1, said)
        self.assertNotIn("LEFT-BY-TASK-A", self.bash(self.other, 'cat "$npm_config_cache/planted"'))
        self.assertNotIn("LEFT-BY-TASK-A", self.bash(self.other, f'cat "{planted[0]}"'))
        self.bash(self.other, f'echo replaced > "{planted[0]}"')
        self.assertEqual(planted[0].read_text(), "LEFT-BY-TASK-A\n")


if __name__ == "__main__":
    unittest.main()
