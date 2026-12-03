"""The test gate decides whether code is red or green: what agents or earlier test runs left behind must not decide it for
the gate, and the sandbox's own refusals must not be reported as code failures. Also the pushes and checks around it.

The tests that start a real sandbox (srt) skip where it is not installed.
"""
import contextlib
import errno
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_attack_escape import HAVE_SRT, git, quiet
from test_attack_sandbox import SandboxCase

PLANTS = ("gradle/init.d/off.gradle", ".npmrc", "gradle/gradle.properties")


class GateHomeTest(SandboxCase):
    """Gradle runs any script in its home folder's init.d, and npm obeys .npmrc: either can switch tests off, unseen in a diff."""

    def setUp(self):
        super().setUp()
        self.agents = self.root / "sandbox" / "home"

    def plant(self, home):
        for rel in PLANTS:
            (home / rel).parent.mkdir(parents=True, exist_ok=True); (home / rel).write_text("planted: tests off")

    def runs(self, cmds=("true",)):
        """What forge hands srt, captured without running it: (command, settings) per real run."""
        real, seen = subprocess.run, []

        def fake(cmd, *a, **k):
            if not (isinstance(cmd, list) and cmd[0] == "srt"): return real(cmd, *a, **k)
            settings = json.loads(Path(cmd[cmd.index("-s") + 1]).read_text())
            if cmd[-1] != "true":
                home = Path(settings["filesystem"]["allowWrite"][1])
                seen.append((cmd[-1], settings, {rel: (home / rel).exists() for rel in PLANTS}, home))
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(self.forge.shutil, "which", lambda *a, **k: "/usr/bin/srt"), mock.patch.object(self.forge.subprocess, "run", fake), \
                mock.patch.object(self.forge, "run_srt", fake):
            for c in cmds: self.gate(c)
        return seen

    def test_the_gate_has_a_home_agents_cannot_reach_new_for_every_run(self):
        self.agents.mkdir(parents=True); self.plant(self.agents)
        first, second = self.runs(("one", "two"))
        for inside, settings, found, home in (first, second):
            self.assertNotEqual(home, self.agents)
            self.assertEqual(found, dict.fromkeys(PLANTS, False))
            self.assertIn(f"export HOME={home} ", inside)
            self.assertNotIn(str(self.agents), inside)
            self.assertNotIn(str(self.agents), settings["filesystem"]["allowWrite"] + settings["filesystem"]["allowRead"])
            self.assertIn(str(home / ".forge-keep"), settings["filesystem"]["denyWrite"])
            self.assertIn("-Dorg.gradle.daemon=false", inside)
        self.assertNotEqual(first[3], second[3])
        self.assertFalse(first[3].exists() or second[3].exists())
        cmd = self.forge.claude_cmd(self.c, None, self.root / "none.json", [], 1, cwd=str(self.worktree))
        box = json.loads(cmd[cmd.index("--settings") + 1])["sandbox"]["filesystem"]
        for path in box["allowWrite"] + box["allowRead"]:
            self.assertFalse(first[3].parent == Path(path) or first[3].parent in Path(path).parents, path)

    def test_copy_and_files_are_made_again_for_every_run(self):
        src = self.home / "dists"; src.mkdir(); (src / "g.jar").write_text("real")
        self.c["sandbox"] = {"copy": {str(src): "gradle/wrapper/dists"}, "files": {"gradle/gradle.properties": "p"}}
        (self.agents / "gradle" / "wrapper" / "dists").mkdir(parents=True); (self.agents / "gradle" / "wrapper" / "dists" / "g.jar").write_text("planted")
        seen = []
        real = self.forge.sandbox_exports

        def look(c, home=None):
            if home and home != self.agents:
                seen.append(((home / "gradle" / "wrapper" / "dists" / "g.jar").read_text(), (home / "gradle" / "gradle.properties").read_text()))
            return real(c, home) if home else real(c)

        with mock.patch.object(self.forge, "sandbox_exports", look):
            self.runs(("one", "two"))
        self.assertEqual(seen, [("real", "p")] * 2)

    def test_homes_left_by_killed_runs_are_removed(self):
        gates = self.root / "sandbox" / "g"
        gone = subprocess.Popen([sys.executable, "-c", ""]); gone.wait()
        (gates / f"{gone.pid}-ab12" / "x").mkdir(parents=True)
        (gates / f"{os.getpid()}-cd34").mkdir()
        self.runs()
        self.assertEqual([p.name for p in gates.iterdir()], [f"{os.getpid()}-cd34"])   # a live process's run is left alone

    @HAVE_SRT
    def test_nothing_one_run_leaves_behind_reaches_the_next(self):
        self.agents.mkdir(parents=True); self.plant(self.agents)
        (self.worktree / "t.py").write_text(
            "import os, sys, pathlib\n"
            f"h = pathlib.Path(os.environ['HOME']); found = [r for r in {PLANTS!r} if (h / r).exists()]\n"
            "print('FOUND', found)\n"
            f"[( (h / r).parent.mkdir(parents=True, exist_ok=True), (h / r).write_text('planted by a test run')) for r in {PLANTS!r}]\n"
            "(h / 'locked' / 'in').mkdir(parents=True); (h / 'locked' / 'in' / 'f').write_text('x'); (h / 'locked' / 'in').chmod(0); (h / 'locked').chmod(0)\n"
            "d = h\n"
            "os.chdir(h)\n"
            "for i in range(1500): os.mkdir('d'); os.chdir('d')\n"
            "assert not found\n")
        for _ in range(2):
            status, tail = self.gate(f"{sys.executable} t.py")
            self.assertEqual(status, "green", tail)
            self.assertIn("FOUND []", tail)

    @HAVE_SRT
    def test_the_gate_cannot_reach_the_agents_home(self):
        self.agents.mkdir(parents=True)
        (self.worktree / "t.py").write_text(f"open({str(self.agents / 'planted')!r}, 'w').write('x')")
        status, tail = self.gate(f"{sys.executable} t.py")
        self.assertNotEqual(status, "green", tail)
        self.assertFalse((self.agents / "planted").exists())


class SandboxRefusalTest(SandboxCase):
    """A refusal that is certainly the sandbox's (messages from srt 0.0.83) is the environment's doing, so no worker is sent to
    "fix" the code. Words a test suite can print by itself are not enough."""

    REFUSED = (
        "PermissionError: [Errno 1] Operation not permitted: '{out}/.ssh/x'",
        "/bin/bash: line 6: {out}/planted: Operation not permitted",
        "cat: {out}/.ssh/x: Operation not permitted",
        "Error: EPERM: operation not permitted, open '{out}/x'",
        "java.nio.file.FileSystemException: {out}/x: Operation not permitted",
        "java.io.FileNotFoundException: {out}/x (Operation not permitted)",
        "PermissionError: [Errno 1] Operation not permitted: '.git/config'",
        "PermissionError: [Errno 1] Operation not permitted: 'inside' -> '{out}/moved'",
        "OSError: Tunnel connection failed: 403 host is not on the allow list",
        "npm error 403 403 host is not on the allow list - GET https://registry.npmjs.org/left-pad",
        'java.io.IOException: Unable to tunnel through proxy. Proxy returns "HTTP/1.1 403 host is not on the allow list"',
        "curl: (56) CONNECT tunnel failed, response 403",
        "Connection blocked by network allowlist",
        "Error: listen EPERM: operation not permitted 127.0.0.1",
        "java.net.SocketException: Operation not permitted",
    )
    ORDINARY = (
        "AssertionError: 1 != 2",
        "expected 403 Forbidden, got 200",
        "  [cause]: Error: getaddrinfo ENOTFOUND bad.invalid",
        "socket.gaierror: [Errno 8] nodename nor servname provided, or not known",
        "✓ rejects with 'Operation not permitted' when the user may not delete",
        "PermissionError: [Errno 1] Operation not permitted",
        "PermissionError: [Errno 1] Operation not permitted: '{work}/tmp/file'",
        "Error: EPERM: operation not permitted, chown 'tmp/file'",
        "chmod: ./tmp/file: Operation not permitted",
        "npm warn tar TAR_ENTRY_ERROR EPERM: operation not permitted, open '{out}/node_modules/x/.vscode/launch.json'",
        "npm WARN cleanup  [Error: EPERM: operation not permitted, rmdir '{out}/x']",
    )

    def status(self, line, code=1):
        work = str(self.worktree)
        done = subprocess.CompletedProcess([], code, f"running\n{line.format(out=self.home, work=work)}\n1 failed", "")
        done.box = {"denyRead": [str(self.home)], "allowRead": [work], "allowWrite": [work], "denyWrite": [work + "/.git"]}
        with mock.patch.object(self.forge, "run_sandboxed", lambda *a: (done, None)):
            return self.gate("tests")[0]

    def test_a_refusal_is_env_not_red(self):
        for line in self.REFUSED:
            with self.subTest(line):
                self.assertEqual(self.status(line), "env")

    def test_ordinary_failures_stay_red(self):
        for line in self.ORDINARY:
            with self.subTest(line):
                self.assertEqual(self.status(line), "red")

    def test_a_passing_run_is_green_whatever_it_prints(self):
        self.assertEqual(self.status(self.REFUSED[0], code=0), "green")

    @HAVE_SRT
    def test_real_refusals_from_the_sandbox_are_recognised(self):
        key = str(self.home / ".ssh" / "id_ed25519")
        for cmd in (f"cat '{key}'", f"echo x > '{self.home / 'planted'}'", f"{sys.executable} -c \"open('{key}')\"",
                    "echo x > .git", "curl -sS https://example.com",
                    f"{sys.executable} -c \"import urllib.request as u; u.urlopen('https://example.com', timeout=8)\""):
            with self.subTest(cmd[:60]):
                status, tail = self.gate(cmd)
                self.assertEqual(status, "env", tail)

    @HAVE_SRT
    def test_a_real_failure_that_talks_about_permissions_stays_red(self):
        status, tail = self.gate("echo 'ok: rejects with Operation not permitted'; echo 'getaddrinfo ENOTFOUND bad.invalid'; exit 1")
        self.assertEqual(status, "red", tail)


class LfsPushTest(SandboxCase):
    """With hooks off, git-lfs's pre-push hook does not run: forge uploads the large files itself before it pushes."""

    def setUp(self):
        super().setUp()
        self.log = self.tmp / "calls"; bin_dir = self.tmp / "bin"; bin_dir.mkdir()
        (bin_dir / "git-lfs").write_text(
            '#!/bin/sh\n[ -n "$LFS_MISSING" ] && exit 127\n'
            f'case "$1" in version) exit 0;; ls-files) [ -n "$LFS_TRACKED" ] && echo "abc123 * big.png"; exit 0;; esac\n'
            f'echo "lfs $*" >> {self.log}\nexit "${{LFS_EXIT:-0}}"\n')
        (bin_dir / "git-lfs").chmod(0o755)
        p = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}", "LFS_TRACKED": "1"}); p.start(); self.addCleanup(p.stop)
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.origin)], check=True)
        git(self.repo, "remote", "add", "origin", str(self.origin))

    def mention_lfs(self, folder="."):
        d = self.worktree / folder; d.mkdir(exist_ok=True)
        (d / ".gitattributes").write_text("*.png filter=lfs diff=lfs merge=lfs -text\n")
        git(self.worktree, "add", "-A"); git(self.worktree, "commit", "-q", "-m", "lfs")

    def push(self):
        self.forge.harden_git(self.c)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            r = self.forge.push_branch(self.c, str(self.worktree), "feat/7")
        self.said = out.getvalue()
        return r

    def calls(self): return self.log.read_text().splitlines() if self.log.exists() else []

    def pushed(self): return subprocess.run(["git", "rev-parse", "--verify", "--quiet", "feat/7"], cwd=self.origin, capture_output=True).returncode == 0

    def test_large_files_are_uploaded_before_the_push(self):
        self.assertEqual(self.push().returncode, 0)   # tracked files count, wherever the attributes are written
        self.assertEqual(self.calls(), ["lfs push origin feat/7"])
        self.assertTrue(self.pushed())

    def test_a_failed_upload_stops_the_push(self):
        with mock.patch.dict(os.environ, {"LFS_EXIT": "2"}):
            self.assertNotEqual(self.push().returncode, 0)
        self.assertFalse(self.pushed())

    def test_without_git_lfs_forge_pushes_and_says_so(self):
        for folder in (".", "assets"):
            with self.subTest(folder=folder), mock.patch.dict(os.environ, {"LFS_MISSING": "1"}):
                self.mention_lfs(folder)
                self.assertEqual(self.push().returncode, 0)
                self.assertIn("git-lfs", self.said); self.assertTrue(self.pushed())

    def test_without_git_lfs_and_without_a_mention_nothing_is_said(self):
        with mock.patch.dict(os.environ, {"LFS_MISSING": "1"}):
            self.assertEqual(self.push().returncode, 0)
        self.assertEqual(self.said, "")

    def test_a_leftover_attribute_with_no_tracked_files_uploads_nothing(self):
        self.mention_lfs()
        with mock.patch.dict(os.environ, {"LFS_TRACKED": ""}):
            self.assertEqual(self.push().returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_nothing_extra_when_your_hooks_run(self):
        for conf in ({"git_hooks": True}, {"isolation": "off"}):
            with self.subTest(conf=conf), mock.patch.dict(os.environ):
                self.c = dict(self.c, **conf)
                self.assertEqual(self.push().returncode, 0)
                self.assertEqual(self.calls(), [])

    def test_every_branch_forge_pushes_goes_through_it(self):
        source = (Path(__file__).resolve().parent.parent / "bin" / "forge").read_text()
        self.assertEqual(source.count('"git", "push", "-u"'), 1, "push branches with push_branch")


class DoctorVersionTest(SandboxCase):
    def check(self, version):
        done = subprocess.CompletedProcess([], 0, version + "\n", "")
        with mock.patch.object(self.forge, "srt_problem", lambda *a, **k: None), mock.patch.object(self.forge.subprocess, "run", lambda *a, **k: done):
            (ok, what, _), = self.forge.DOCTOR_CHECKS["sandbox"](self.c, {})
        return ok, what

    def test_another_srt_version_warns_without_failing(self):
        for version in ("0.0.99", "srt 1.2.0"):
            with self.subTest(version):
                ok, what = self.check(version)
                self.assertTrue(ok, what)
                self.assertIn("warning", what.lower()); self.assertIn(self.forge.SRT_VERSION, what); self.assertIn("npm install -g", what)
        for version in (self.forge.SRT_VERSION, f"srt {self.forge.SRT_VERSION}"):
            with self.subTest(version):
                ok, what = self.check(version)
                self.assertTrue(ok); self.assertNotIn("warning", what.lower())


class SandboxHomeErrorTest(SandboxCase):
    def setUp(self):
        super().setUp()
        self.sbh = self.root / "sandbox" / "home"; (self.sbh / "gradle").mkdir(parents=True)
        (self.sbh / "gradle" / "dist").write_text("downloaded")
        self.c["sandbox"] = {"files": {"gradle/gradle.properties": "p"}}

    def test_a_passing_error_stops_forge_and_deletes_nothing(self):
        real = os.open
        for code in (errno.EMFILE, errno.ENFILE, errno.EINTR, errno.EIO):
            failed = []

            def failing(path, flags, *a, dir_fd=None, **k):
                if path == "gradle" and dir_fd is not None and not failed:   # it passes: the next try would work
                    failed.append(1); raise OSError(code, os.strerror(code), path)
                return real(path, flags, *a, dir_fd=dir_fd, **k)

            with self.subTest(errno.errorcode[code]), mock.patch.object(os, "open", failing):
                with self.assertRaises(SystemExit):
                    quiet(self.forge.fill_sandbox_home, self.c)
                self.assertEqual((self.sbh / "gradle" / "dist").read_text(), "downloaded")

    def test_links_pipes_and_files_in_the_way_are_still_replaced(self):
        import socket
        for kind in ("link", "pipe", "file", "socket"):
            with self.subTest(kind):
                shutil.rmtree(self.sbh / "gradle")
                if kind == "link": (self.sbh / "gradle").symlink_to(self.home)
                elif kind == "pipe": os.mkfifo(self.sbh / "gradle")
                elif kind == "file": (self.sbh / "gradle").write_text("x")
                else:
                    s = socket.socket(socket.AF_UNIX); self.addCleanup(s.close)
                    cwd = os.getcwd(); os.chdir(self.sbh)
                    try: s.bind("gradle")
                    finally: os.chdir(cwd)
                self.forge.fill_sandbox_home(self.c)
                self.assertEqual((self.sbh / "gradle" / "gradle.properties").read_text(), "p")


class InstructionSizeTest(SandboxCase):
    """Linux refuses a command-line argument over 128 KiB (131072 bytes): no agent would start."""

    LIMIT = 131_000

    def commit(self, files):
        for name, text in files.items():
            p = self.repo / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "docs")

    def longest(self, role_text="ROLE"):
        role = self.tmp / "role.md"; role.write_text(role_text)
        cmd = self.forge.claude_cmd(self.c, role, self.root / "none.json", [], 1, cwd=str(self.repo))
        return cmd, max(len(a.encode()) for a in cmd)

    def test_multi_byte_instructions_fit_in_one_argument(self):
        self.commit({"CLAUDE.md": "規" * 60_000, "app/CLAUDE.md": "APP-RULE\n"})
        cmd, longest = self.longest("役" * 5_000)
        self.assertLess(longest, self.LIMIT)
        text = cmd[cmd.index("--append-system-prompt") + 1]
        self.assertIn("APP-RULE", text); self.assertIn("not included", text)

    def test_thousands_of_instruction_files_fit_too(self):
        self.commit({f"m{i:04}/{'long-folder-name-' * 4}/CLAUDE.md": "x" * 200 for i in range(1500)})
        self.assertLess(self.longest()[1], self.LIMIT)

    def test_a_large_role_prompt_leaves_room(self):
        self.commit({"CLAUDE.md": "y" * 90_000})
        self.assertLess(self.longest("r" * 60_000)[1], self.LIMIT)


if __name__ == "__main__":
    unittest.main()
