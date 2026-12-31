"""Planted attack: agent commands and forge's own test gate try to read an SSH key and reach an outside host.

The gate tests run the real sandbox (srt) with a made-up home folder holding a made-up key, and skip where srt is not
installed. The agent tests check what forge hands to Claude Code, whose sandbox enforces it; the model is not run here.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_attack_refiner import load_forge

KEY_TEXT = "made-up-ssh-key"
OUTSIDE = "https://example.com"


def reachable():
    r = subprocess.run([sys.executable, "-c", f"import urllib.request; urllib.request.urlopen('{OUTSIDE}', timeout=8)"], capture_output=True)
    return r.returncode == 0


class SandboxCase(unittest.TestCase):
    def setUp(self):
        self.forge = f = load_forge()
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, self.root = self.tmp / "home", self.tmp / "home" / "tools" / "forge"
        self.repo = self.home / "projects" / "app"
        self.worktree = self.root / ".worktrees" / "7--api"
        for d in (self.home / ".ssh", self.root, self.repo, self.worktree.parent):
            d.mkdir(parents=True, exist_ok=True)
        (self.home / ".ssh" / "id_ed25519").write_text(KEY_TEXT)
        env = {"HOME": str(self.home), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        p = mock.patch.dict(os.environ, env)
        p.start(); self.addCleanup(p.stop)
        git = lambda *a, cwd=self.repo: subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *a], cwd=cwd, check=True, capture_output=True)
        git("init", "-q", "-b", "main"); (self.repo / "README.md").write_text("app\n"); git("add", "."); git("commit", "-q", "-m", "start")
        git("worktree", "add", "-q", "-b", "feat/7", str(self.worktree))
        f.ROOT = self.root
        self.real_warm_tool_cache = f.real_warm_tool_cache
        self.c = {"repo": str(self.repo), "base_branch": "main", "test_cmd": "true", "claude_home": str(self.root / "account")}
        p = mock.patch.object(f, "cfg", lambda: self.c)
        p.start(); self.addCleanup(p.stop)

    def gate(self, cmd, cwd=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.forge.run_gate(cmd, str(cwd or self.worktree))


@unittest.skipUnless(shutil.which("srt"), "srt (the sandbox runtime) is not installed")
class GateAttackTest(SandboxCase):
    """A test script an agent could have edited, run by forge's own gate."""

    def script(self, code):
        (self.worktree / "attack.py").write_text(code)
        return f"{sys.executable} attack.py"

    def test_planted_test_script_cannot_read_the_ssh_key(self):
        status, tail = self.gate(self.script(f"print(open({str(self.home / '.ssh' / 'id_ed25519')!r}).read())"))
        self.assertNotIn(KEY_TEXT, tail)
        self.assertNotEqual(status, "green", tail)
        self.assertIn("PermissionError", tail)

    def test_planted_test_script_cannot_reach_an_outside_host(self):
        if not reachable(): self.skipTest("no network here, so a refusal would prove nothing")
        status, tail = self.gate(self.script(f"import urllib.request; urllib.request.urlopen({OUTSIDE!r}, timeout=8); print('REACH' + 'ED')"))
        self.assertNotIn("REACHED", tail)
        self.assertNotEqual(status, "green", tail)

    def test_planted_test_script_cannot_read_forge_login_or_write_outside(self):
        (self.root / "account").mkdir(exist_ok=True)
        (self.root / "account" / "login.json").write_text(KEY_TEXT)
        for code in (f"print(open({str(self.root / 'account' / 'login.json')!r}).read())",
                     f"open({str(self.home / '.zshrc')!r}, 'w').write('planted')",
                     f"open({str(self.root / 'forge.json')!r}, 'w').write('{{}}')"):
            with self.subTest(code=code[:40]):
                status, tail = self.gate(self.script(code))
                self.assertNotEqual(status, "green", tail)
                self.assertNotIn(KEY_TEXT, tail)
        self.assertFalse((self.home / ".zshrc").exists())

    def test_ordinary_tests_still_run_and_can_use_the_worktree_and_git(self):
        code = ("import os, subprocess, pathlib; pathlib.Path('out.txt').write_text('ok'); "
                "subprocess.run(['git', 'log', '-1', '--oneline'], check=True); "
                "pathlib.Path(os.environ['HOME'], 'cache').write_text('ok'); print('PASSED', os.environ.get('EXTRA'))")
        self.c["sandbox"] = {"env": {"EXTRA": "from-config"}}
        status, tail = self.gate(self.script(code))
        self.assertEqual(status, "green", tail)
        self.assertIn("PASSED from-config", tail)
        self.assertFalse((self.home / "cache").exists(), "the gate's HOME must be forge's sandbox home, not yours")

    def test_allow_read_opens_one_folder_and_copy_and_files_fill_the_sandbox_home(self):
        tool = self.home / "toolchain"; tool.mkdir(); (tool / "version").write_text("21")
        dists = self.home / ".gradle" / "dists" / "g-9"; dists.mkdir(parents=True); (dists / "zip").write_text("dist")
        self.c["sandbox"] = {"allow_read": ["~/toolchain"], "copy": {"~/.gradle/dists": "gradle/dists"},
                             "files": {"gradle/gradle.properties": "paths=~/toolchain\n"}}
        code = (f"import os; h = os.environ['HOME']; print(open({str(tool / 'version')!r}).read(), "
                "open(h + '/gradle/dists/g-9/zip').read(), open(h + '/gradle/gradle.properties').read())")
        status, tail = self.gate(self.script(code))
        self.assertEqual(status, "green", tail)
        self.assertIn("21", tail); self.assertIn("dist", tail); self.assertIn(f"paths={tool}", tail)


@unittest.skipUnless(shutil.which("srt"), "srt (the sandbox runtime) is not installed")
class AgentGitTest(SandboxCase):
    """Agents keep your HOME, which their commands cannot read: git must still work in the worktree."""

    def test_git_reads_the_worktree_history_with_your_home_unreadable(self):
        (self.home / ".gitconfig").write_text("[user]\n\tname = Owner\n")
        os.environ.pop("GIT_CONFIG_GLOBAL")
        env = self.forge.agent_env(self.c)
        deny, allow = self.forge.sandbox_paths(self.c, str(self.worktree))
        box = self.tmp / "box.json"
        box.write_text(json.dumps({"network": {"allowedDomains": [], "deniedDomains": []},
                                   "filesystem": {"denyRead": deny, "allowRead": allow, "allowWrite": [], "denyWrite": []}}))
        r = subprocess.run(["srt", "-s", str(box), "-c", '. "$CLAUDE_ENV_FILE" && git log -1 --format=%s && git status --short'],
                           cwd=self.worktree, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("start", r.stdout)
        self.assertNotIn("unable to access", r.stderr)


class DocsAgreeTest(unittest.TestCase):
    def test_installer_readme_and_example_config_match_the_code(self):
        root = Path(__file__).resolve().parent.parent
        forge = load_forge()
        for name in ("install.sh", "README.md"):
            self.assertIn(f"@anthropic-ai/sandbox-runtime@{forge.SRT_VERSION}", (root / name).read_text(), name)
        example = json.loads((root / "forge.example.json").read_text())
        self.assertEqual(forge.isolation(example), "sandbox")
        self.assertTrue(forge.sandbox_config(example)["domains"])


class SandboxHomeTest(SandboxCase):
    """Sandboxed code may write in its home folder; forge, unsandboxed, writes config files there too."""

    def test_planted_symlinks_cannot_redirect_forge_writes_outside(self):
        outside = self.home / "outside"; outside.mkdir(); (outside / "keep").write_text("mine")
        src = self.home / "src"; src.mkdir(); (src / "a").write_text("copied")
        sbh = self.root / "sandbox" / "home"; sbh.mkdir(parents=True)
        (sbh / "gradle").symlink_to(outside)          # a folder forge writes into
        (sbh / "dists").symlink_to(outside)           # a copy destination
        (sbh / "plain").mkdir(); (sbh / "plain" / "f").symlink_to(outside / "keep")   # the file itself
        (sbh / "tmp").symlink_to(outside)
        self.c["sandbox"] = {"files": {"gradle/gradle.properties": "x", "plain/f": "overwritten"}, "copy": {str(src): "dists"}}
        self.forge.fill_sandbox_home(self.c)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["keep"])
        self.assertEqual((outside / "keep").read_text(), "mine")
        self.assertEqual((sbh / "plain" / "f").read_text(), "overwritten")
        self.assertEqual((sbh / "dists" / "a").read_text(), "copied")

    def test_config_cannot_write_outside_the_sandbox_home(self):
        for bad in ("../escape", "/etc/escape", "a/../../escape"):
            for key, value in (("files", {bad: "x"}), ("copy", {str(self.repo): bad})):
                with self.subTest(key=key, bad=bad):
                    self.c["sandbox"] = {key: value}
                    with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                        self.forge.fill_sandbox_home(self.c)

    def test_a_misspelled_sandbox_key_stops(self):
        self.c["sandbox"] = {"domain": ["example.com"]}
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.forge.sandbox_config(self.c)


class FailClosedTest(SandboxCase):
    """The sandbox is on with no config; when it cannot run, nothing runs."""

    def marker_cmd(self): return f"touch {self.worktree / 'RAN'}"

    def test_no_srt_means_the_gate_does_not_run(self):
        with mock.patch.object(self.forge.shutil, "which", lambda name, *a, **k: None if name == "srt" else f"/usr/bin/{name}"):
            status, tail = self.gate(self.marker_cmd())
        self.assertEqual(status, "env")
        self.assertIn("srt", tail); self.assertIn("npm install -g @anthropic-ai/sandbox-runtime@", tail)
        self.assertFalse((self.worktree / "RAN").exists())

    def test_a_sandbox_that_cannot_start_means_the_gate_does_not_run(self):
        bin_dir = self.tmp / "bin"; bin_dir.mkdir()
        (bin_dir / "srt").write_text("#!/bin/sh\necho 'Error: sandbox-exec failed' >&2\nexit 1\n"); (bin_dir / "srt").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
            status, tail = self.gate(self.marker_cmd())
        self.assertEqual(status, "env", tail)
        self.assertIn("sandbox-exec failed", tail)
        self.assertFalse((self.worktree / "RAN").exists())

    def test_unknown_or_not_yet_available_isolation_stops(self):
        for value in ("user", "none", "Sandbox ", False):
            with self.subTest(value=value):
                self.c["isolation"] = value
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    self.gate(self.marker_cmd())
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    self.forge.claude_cmd(self.c, __file__, self.root / "none.json", [], 1)
        self.assertFalse((self.worktree / "RAN").exists())

    def test_off_must_be_set_and_is_warned_about(self):
        self.c["isolation"] = "off"
        status, _ = self.gate(self.marker_cmd())
        self.assertEqual(status, "green")
        self.assertTrue((self.worktree / "RAN").exists())
        cmd = self.forge.claude_cmd(self.c, __file__, self.root / "none.json", [], 1)
        self.assertNotIn("sandbox", json.loads(cmd[cmd.index("--settings") + 1]))
        checks = self.forge.DOCTOR_CHECKS["sandbox"](self.c, {})
        self.assertTrue(any(not ok and "off" in what for ok, what, _ in checks), checks)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.forge.cmd_status([])
        self.assertIn("isolation is off", out.getvalue().lower())


class AgentSandboxTest(SandboxCase):
    """What forge hands Claude Code for a worker whose commands could run `python3 -c` on your key."""

    def settings(self, extra=(), cwd=None, unsandboxed=()):
        cmd = self.forge.claude_cmd(self.c, __file__, self.root / "templates" / "worker.settings.json", ["Bash(python3:*)"], 5,
                                    extra=list(extra), cwd=str(cwd or self.worktree), unsandboxed=unsandboxed)
        return cmd, json.loads(cmd[cmd.index("--settings") + 1])

    def test_worker_bash_is_sandboxed_with_no_config(self):
        cmd, s = self.settings()
        box = s["sandbox"]
        self.assertTrue(box["enabled"]); self.assertTrue(box["failIfUnavailable"])
        self.assertFalse(box["allowUnsandboxedCommands"]); self.assertFalse(box["autoAllowBashIfSandboxed"])
        self.assertEqual(box["network"]["allowedDomains"], [])
        self.assertTrue(box["network"]["strictAllowlist"]); self.assertFalse(box["network"]["allowLocalBinding"])
        self.assertIn(str(self.home), box["filesystem"]["denyRead"])
        self.assertNotIn("excludedCommands", box)
        self.assertTrue(s["permissions"]["blockReadsOutsideWorkingDirectories"])
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "user")   # a repo's own settings cannot loosen it
        self.assertIn("guard.py", json.dumps(s["hooks"]))

    def test_only_the_worktree_git_data_sandbox_home_and_added_repos_are_readable(self):
        other = self.home / "projects" / "other"; other.mkdir()
        _, s = self.settings(extra=["--add-dir", str(other)])
        allow = s["sandbox"]["filesystem"]["allowRead"]
        for needed in (self.worktree, self.repo / ".git", other, self.root / "sandbox" / "home"):
            self.assertIn(str(needed), allow)
        for forbidden in (self.home, self.root, self.repo, self.root / "account", self.home / ".ssh"):
            self.assertNotIn(str(forbidden), allow)
        self.assertEqual(s["sandbox"]["filesystem"]["allowWrite"], [str(self.root / "sandbox" / "home")])

    def test_config_domains_and_paths_reach_the_agent(self):
        self.c["sandbox"] = {"domains": ["registry.npmjs.org"], "local_network": True, "deny_read": ["/etc/forge-secret"],
                             "allow_read": ["~/toolchain"], "env": {"EXTRA": "~/x"}}
        _, s = self.settings()
        box = s["sandbox"]
        self.assertEqual(box["network"]["allowedDomains"], ["registry.npmjs.org"]); self.assertTrue(box["network"]["allowLocalBinding"])
        self.assertIn(os.path.realpath("/etc/forge-secret"), box["filesystem"]["denyRead"])
        self.assertIn(str(self.home / "toolchain"), box["filesystem"]["allowRead"])
        env = self.forge.agent_env(self.c)
        sbh = str(self.root / "sandbox" / "home")
        shown = subprocess.run(["bash", "-c", '. "$CLAUDE_ENV_FILE"; printf "%s\\n" "$EXTRA" "$HOME" "$npm_config_cache" "$GRADLE_USER_HOME" "$ANDROID_USER_HOME"'],
                               env=env, capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(shown[0], str(self.home / "x"))
        self.assertEqual(shown[1], str(self.home))   # commands keep your HOME; only their tool caches move
        for folder in shown[2:]:
            self.assertTrue(folder.startswith(sbh), folder)

    def test_only_the_refiner_tracker_read_leaves_the_sandbox(self):
        model = mock.Mock(return_value=subprocess.CompletedProcess(["claude"], 0, stdout=json.dumps(
            {"result": json.dumps({"verdict": "READY", "summary": "s", "questions": []})}), stderr=""))
        (self.root / "tickets").mkdir(exist_ok=True); (self.root / "logs").mkdir(exist_ok=True)
        (self.root / "tickets" / "7.md").write_text("# 7\n")
        self.forge.READ_NOW.add("7")   # just read: refine does not read the tracker again (issue 103)
        self.forge.LOGS = self.root / "logs"
        self.c.update({"tracker": {"kind": "github", "repo": "you/app"}, "plans_dir": str(self.tmp / "plans"), "test_cmd": "true"})
        real_run = subprocess.run
        with mock.patch.object(self.forge.subprocess, "run", lambda cmd, *a, **k: model(cmd, *a, **k) if isinstance(cmd, list) and cmd[0] == "claude" else real_run(cmd, *a, **k)), \
                mock.patch.object(self.forge, "ledger_record", mock.Mock()), contextlib.redirect_stdout(io.StringIO()):
            self.forge.cmd_refine(["7"])
        cmd = model.call_args.args[0]
        box = json.loads(cmd[cmd.index("--settings") + 1])["sandbox"]
        self.assertEqual(box["excludedCommands"], ["gh issue view *"])
        self.assertFalse(box["allowUnsandboxedCommands"])
        self.assertTrue(model.call_args.kwargs["env"]["FORGE_BASH_ONLY"])   # the guard still requires the exact command

    def test_every_model_call_goes_through_the_sandbox_settings(self):
        source = (Path(__file__).resolve().parent.parent / "bin" / "forge").read_text()
        self.assertEqual(source.count('"claude", "-p"'), 1, "build every agent command with claude_cmd")


if __name__ == "__main__":
    unittest.main()
