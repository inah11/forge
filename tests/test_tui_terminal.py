"""forge tui (issue 74) as you run it: the real command in a pseudo-terminal, so the curses code (colours, painting, keys, resize,
refresh) is run too. It reads words out of the terminal stream; what each screen looks like is tests/test_tui.py's job."""
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UTF8 = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
ESCAPES = re.compile(r"\x1b(?:\[[0-9;?]*[@-~]|[()][A-Z0-9]|[=>78M])")
COLOUR = re.compile(r"\x1b\[(?:[0-9;]*;)?(?:3[0-7]|4[0-7]|9[0-7]|10[0-7]|[34]8;5;[0-9]+)m")
PLANTED = "evil\x1b]0;pwned\x07goal"


class Terminal:
    """`forge tui` running in a pseudo-terminal of a given size."""
    def __init__(self, forge_dir, w, h, env):
        self.seen = ""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:   # the child: only exec, whatever happens
            try:
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", h, w, 0, 0))
                os.execve(sys.executable, [sys.executable, str(forge_dir / "bin" / "forge"), "tui"], env)
            finally:
                os._exit(127)
        self.status = None

    def read(self, seconds):
        if not select.select([self.fd], [], [], seconds)[0]: return True
        try: data = os.read(self.fd, 65536)
        except OSError: return False
        self.seen += data.decode("utf-8", "replace"); return bool(data)

    def text(self): return ESCAPES.sub(" ", self.seen)

    def wait_for(self, word, timeout=15):
        end = time.time() + timeout
        while word not in self.text():
            if time.time() > end or not self.read(0.1): raise AssertionError(f"never showed {word!r}; got: {self.text()[-600:]!r}")

    def send(self, keys, expect):
        self.seen = ""; os.write(self.fd, keys); self.wait_for(expect)

    def resize(self, w, h, expect):
        self.seen = ""; fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", h, w, 0, 0)); os.kill(self.pid, signal.SIGWINCH); self.wait_for(expect)

    def exit_code(self, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            self.read(0.1)
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid: self.status = os.waitstatus_to_exitcode(status); return self.status
        raise AssertionError("forge tui did not exit")

    def close(self):
        if self.status is None:
            try: os.kill(self.pid, signal.SIGKILL); os.waitpid(self.pid, 0)
            except (ProcessLookupError, ChildProcessError): pass
        os.close(self.fd)


class RealTerminal(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name in ("bin", "forge"): shutil.copytree(ROOT / name, self.tmp / name, ignore=shutil.ignore_patterns("__pycache__"))
        (self.tmp / "forge.json").write_text(json.dumps({"repo": str(self.tmp), "plans_dir": str(self.tmp / "plans")}))
        self.task = self.tmp / "tasks" / "7--alpha"
        self.task.mkdir(parents=True)
        (self.task / "spec.json").write_text(json.dumps({"id": "alpha", "ticket": "7", "goal": PLANTED, "depends_on": []}))
        (self.task / "state.json").write_text(json.dumps({"state": "needs_human", "history": []}))
        (self.task / "summary.md").write_text("zebrafish\n")

    def start(self, w=120, h=32, **env):
        base = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.tmp), "TERM": "xterm-256color", "LANG": UTF8, "LC_ALL": UTF8}
        term = Terminal(self.tmp, w, h, {**base, **env}); self.addCleanup(term.close)
        return term

    def test_draws_takes_keys_resizes_and_quits(self):
        t = self.start()
        t.wait_for("7--alpha"); t.wait_for("Quit")
        self.assertTrue(COLOUR.search(t.seen), "drawn in colour")
        self.assertIn("<U+001B>", t.text()); self.assertNotIn("\x1b]0;pwned", t.seen)
        t.send(b"?", "Everywhere")
        t.send(b"\x1b", "Selected:")
        t.send(b"\r", "zebrafish")
        t.send(b"\x1b", "Selected:")
        t.resize(70, 20, "(now 70×20)")
        t.resize(80, 24, "Selected:")
        os.write(t.fd, b"q"); self.assertEqual(t.exit_code(), 0)

    def test_refresh_keeps_the_last_data_when_a_task_file_is_half_written(self):
        t = self.start(); t.wait_for("7--alpha")
        (self.task / "state.json").write_text('{"state": ')
        t.send(b"r", "refreshed")
        os.write(t.fd, b"\x1bx"); self.assertEqual(t.exit_code(), 0)

    def test_ctrl_c_leaves_cleanly(self):
        t = self.start(); t.wait_for("Quit")
        os.kill(t.pid, signal.SIGINT); self.assertEqual(t.exit_code(), 0)
        self.assertNotIn("Traceback", t.text())

    def test_no_color(self):
        t = self.start(NO_COLOR="1"); t.wait_for("Quit")
        self.assertIsNone(COLOUR.search(t.seen))
        os.write(t.fd, b"q"); self.assertEqual(t.exit_code(), 0)

    def test_eight_colour_terminal(self):
        t = self.start(TERM="xterm"); t.wait_for("Quit")
        self.assertTrue(COLOUR.search(t.seen))
        os.write(t.fd, b"q"); self.assertEqual(t.exit_code(), 0)

    def test_ascii_fallback_when_the_locale_cannot_show_the_glyphs(self):
        t = self.start(LANG="C", LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0"); t.wait_for("Quit")
        self.assertIn("* needs_human", t.text()); self.assertNotIn("●", t.text())
        os.write(t.fd, b"q"); self.assertEqual(t.exit_code(), 0)


if __name__ == "__main__":
    unittest.main()
