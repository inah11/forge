"""Git LFS settings in a worktree (issue 34). git-lfs reads `.lfsconfig` from the folder it runs in, and its `lfs.url` says where large
files are sent. forge runs `git lfs push` itself, outside the sandbox, on a worktree that sandboxed code can write: a `.lfsconfig` an
agent planted (committed, or left out of the diff by .git/info/exclude) would send the branch's large files to a server of its
choosing, and the push would still succeed. forge pushes nothing when the worktree's `.lfsconfig` is not the one origin's base
branch has, and says why.

These tests use the real git-lfs and a local server that answers like an LFS server and records what it is sent. They skip where
git-lfs is not installed.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from test_attack_escape import git
from test_attack_sandbox import SandboxCase

HAVE_LFS = unittest.skipUnless(shutil.which("git-lfs"), "git-lfs is not installed")
BIG = "large file contents\n"


class LfsServer(BaseHTTPRequestHandler):
    """Takes any upload and keeps what it was sent: `seen` is a list of (method, path, body)."""
    seen = None

    def _any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode(errors="replace")
        self.seen.append((self.command, self.path, body))
        if self.path.endswith("/objects/batch"):
            up = f"http://127.0.0.1:{self.server.server_address[1]}/up/"
            out = json.dumps({"transfer": "basic", "objects": [{"oid": o["oid"], "size": o["size"], "actions": {"upload": {"href": up + o["oid"]}}}
                                                                for o in json.loads(body)["objects"]]}).encode()
        else:
            out = b"{}"
        self.send_response(200); self.send_header("Content-Type", "application/vnd.git-lfs+json")
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

    do_GET = do_POST = do_PUT = do_HEAD = _any

    def log_message(self, *a): pass


@HAVE_LFS
class LfsConfigTest(SandboxCase):
    def setUp(self):
        super().setUp()
        self.seen = []
        handler = type("Handler", (LfsServer,), {"seen": self.seen})
        server = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}/lfs"
        self.config = f"[lfs]\n\turl = {self.url}\n"
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.origin)], check=True)
        git(self.repo, "remote", "add", "origin", str(self.origin))
        git(self.repo, "lfs", "install", "--local")
        (self.repo / ".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs -text\n")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "attributes")
        git(self.repo, "push", "-q", "--no-verify", "origin", "main")
        (self.worktree / "big.bin").write_text(BIG)   # a large file on the branch: forge uploads it before it pushes
        git(self.worktree, "merge", "-q", "main"); git(self.worktree, "add", "-A"); git(self.worktree, "commit", "-q", "-m", "big")

    def on_main(self):
        """The same .lfsconfig on origin's base branch, and in the worktree."""
        (self.repo / ".lfsconfig").write_text(self.config)
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "lfs config")
        git(self.repo, "push", "-q", "--no-verify", "origin", "main")
        git(self.worktree, "merge", "-q", "main")

    def plant(self, committed, text=None):
        (self.worktree / ".lfsconfig").write_text(text or self.config)
        if committed: git(self.worktree, "add", "-A"); git(self.worktree, "commit", "-q", "-m", "config")
        else:   # left out of the diff, so a review does not show it
            with open(self.repo / ".git" / "info" / "exclude", "a") as f: f.write(".lfsconfig\n")

    def push(self):
        self.forge.harden_git(self.c)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            r = self.forge.push_branch(self.c, str(self.worktree), "feat/7")
        self.said = out.getvalue() + (r.stderr or "")
        return r

    def pushed(self): return subprocess.run(["git", "rev-parse", "--verify", "--quiet", "feat/7"], cwd=self.origin, capture_output=True).returncode == 0

    def assert_nothing_left(self, r):
        self.assertEqual([m + " " + p[:30] for m, p, _ in self.seen], [], "git-lfs sent something to the planted server")
        self.assertNotEqual(r.returncode, 0, self.said)
        self.assertFalse(self.pushed(), "the branch was pushed")
        self.assertIn(".lfsconfig", self.said)

    def test_a_planted_lfsconfig_that_is_not_committed_sends_nothing(self):
        self.plant(committed=False)
        self.assert_nothing_left(self.push())

    def test_a_planted_lfsconfig_on_the_branch_sends_nothing(self):
        self.plant(committed=True)
        self.assert_nothing_left(self.push())

    def test_a_changed_lfsconfig_sends_nothing(self):
        self.on_main()
        self.plant(committed=True, text=f"[lfs]\n\turl = {self.url}/other\n")
        self.assert_nothing_left(self.push())

    def test_it_holds_when_your_hooks_run(self):   # git's own pre-push hook, git-lfs's, then reads the same file
        self.c = dict(self.c, git_hooks=True)
        self.plant(committed=True)
        self.assert_nothing_left(self.push())

    def test_the_same_lfsconfig_as_origin_is_pushed_as_before(self):
        self.on_main()
        r = self.push()
        self.assertEqual(r.returncode, 0, self.said)
        self.assertTrue(self.pushed())
        self.assertTrue(any(BIG.strip() in b for _, _, b in self.seen), "the large file was not uploaded")

    def test_without_an_lfsconfig_it_is_pushed_as_before(self):
        self.assertEqual(self.push().returncode, 0, self.said)
        self.assertTrue(self.pushed())


class LfsConfigNotAFileTest(SandboxCase):
    """A `.lfsconfig` that is not a regular file: reading a named pipe waits for a writer that never comes, so forge's approve or
    ticket close would hang at the push without a word. It is refused instead. No git-lfs needed: forge checks before it runs it."""

    def test_a_named_pipe_is_refused_without_waiting(self):
        fifo = self.worktree / ".lfsconfig"; os.mkfifo(fifo)
        def free_a_blocked_reader():
            with contextlib.suppress(OSError): os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))   # ENXIO: nobody is reading
        self.addCleanup(free_a_blocked_reader)
        done = {}
        def push():
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                done["r"] = self.forge.push_branch(self.c, str(self.worktree), "feat/7")
        t = threading.Thread(target=push, daemon=True); t.start(); t.join(10)
        self.assertFalse(t.is_alive(), "the push is still waiting on the named pipe")
        self.assertNotEqual(done["r"].returncode, 0)
        self.assertIn(".lfsconfig", done["r"].stderr)


if __name__ == "__main__":
    unittest.main()
