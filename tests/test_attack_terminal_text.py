"""Terminal output (issue 33). Planted attack: agent-written text carries terminal control codes (clear screen, set window title,
cursor moves, bell) to hide or rewrite the lines you read. Every stream forge writes to must show them as <U+XXXX>.

TerminalFilter is the one choke point: it wraps sys.stdout and sys.stderr once, at start-up. The end-to-end tests run the real
entry point (a copy of bin/forge) because that is where the wrapper is installed."""
import io
import json
import os
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_attack_refiner import load_forge

ROOT = Path(__file__).resolve().parent.parent
# What a terminal obeys: clear screen, window title (OSC), 8-bit CSI, bell, backspace, NUL, DEL, carriage return.
PLANTED = ["\x1b[2J", "\x1b]0;pwned\x07", "\x9b2J", "\x07", "\x08", "\x00", "\x7f", "\r", "\x1b[8m"]
ORDINARY = "Zürich ñ 日本語 ✓ → 😀 — e\u0301\tok\n"


def raw_control(text):
    """The characters in text a terminal would act on (tab and newline are ordinary)."""
    return [ch for ch in text if ch not in "\t\n" and (ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F)]


class Stream(io.StringIO):
    """A terminal stand-in: says it is a tty, and counts flushes."""
    flushed = 0

    def isatty(self): return True

    def flush(self): self.flushed += 1; super().flush()


class FilterUnit(unittest.TestCase):
    def setUp(self):
        self.forge = load_forge()

    def wrapped(self):
        raw = Stream()
        return raw, self.forge.TerminalFilter(raw)

    def test_control_characters_show_as_codes(self):
        for evil in PLANTED:
            with self.subTest(evil=evil):
                raw, out = self.wrapped()
                out.write(f"a{evil}b")
                self.assertEqual(raw_control(raw.getvalue()), [])
                self.assertEqual(raw.getvalue(), "a" + "".join(f"<U+{ord(ch):04X}>" if raw_control(ch) else ch for ch in evil) + "b")

    def test_ordinary_text_is_unchanged(self):
        raw, out = self.wrapped()
        out.write(ORDINARY)
        self.assertEqual(raw.getvalue(), ORDINARY)

    def test_joiners_and_emoji_selectors_of_ordinary_writing_are_unchanged(self):
        """Persian (ZWNJ), Hindi and emoji sequences (ZWJ), emoji presentation (VS16) cannot fake a line or run a code."""
        raw, out = self.wrapped()
        writing = "می\u200cخواهم क्\u200dष \U0001F468\u200d\U0001F469 \u26a0\ufe0f"
        out.write(writing)
        self.assertEqual(raw.getvalue(), writing)

    def test_bidi_controls_and_other_invisible_characters_are_still_shown(self):
        for evil in ["\u202e", "\u200f", "\u2066", "\u200b", "\u2028", "\U000E0041", "\ufe00"]:
            with self.subTest(evil=evil):
                raw, out = self.wrapped()
                out.write(f"a{evil}b")
                self.assertEqual(raw.getvalue(), f"a<U+{ord(evil):04X}>b")

    def test_a_code_split_across_two_writes_is_still_shown(self):
        raw, out = self.wrapped()
        out.write("a\x1b"); out.write("[2Jb")
        self.assertEqual(raw_control(raw.getvalue()), [])

    def test_the_stream_still_behaves_like_the_terminal(self):
        raw, out = self.wrapped()
        self.assertTrue(out.isatty())
        out.flush()
        self.assertEqual(raw.flushed, 1)


class EndToEnd(unittest.TestCase):
    """bin/forge run as a program, in a copy of the repo so its folders are a temporary one."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ("bin", "forge"): shutil.copytree(ROOT / d, self.tmp / d, ignore=shutil.ignore_patterns("__pycache__"))
        (self.tmp / "repo").mkdir()
        (self.tmp / "forge.json").write_text(json.dumps({"repo": str(self.tmp / "repo"), "base_branch": "main", "tracker": {"kind": "none"}}))

    def task(self, reason):
        d = self.tmp / "tasks" / "7--a"; d.mkdir(parents=True)
        (d / "spec.json").write_text(json.dumps({"id": "a", "ticket": "7", "jira": "7", "goal": "g", "repo": None, "depends_on": []}))
        (d / "state.json").write_text(json.dumps({"state": "failed", "rounds": 0, "reason": reason}))

    def run_forge(self, *args, env=None):
        r = subprocess.run([sys.executable, str(self.tmp / "bin" / "forge"), *args], capture_output=True, text=True, cwd=self.tmp, timeout=60,
                           env={**os.environ, **(env or {})})
        return r

    def test_status_shows_a_planted_failure_reason_as_codes(self):
        evil = "x" + "".join(PLANTED) + "y"
        self.task(evil)
        r = self.run_forge("status")
        self.assertEqual(raw_control(r.stdout), [], ascii(r.stdout + r.stderr))
        self.assertIn("<U+001B>", r.stdout)

    def test_why_shows_a_planted_failure_reason_as_codes(self):
        evil = "x" + "".join(PLANTED) + "y"
        self.task(evil)
        r = self.run_forge("why", "7--a")
        self.assertEqual(raw_control(r.stdout), [], ascii(r.stdout + r.stderr))
        self.assertIn("<U+001B>", r.stdout)

    def test_error_messages_on_stderr_show_codes_too(self):
        r = self.run_forge("help", "\x1b[31mred")
        self.assertEqual(raw_control(r.stderr), [], ascii(r.stderr))
        self.assertIn("<U+001B>", r.stderr)

    def test_a_crash_traceback_is_plain_text(self):
        """Python 3.13+ colours a traceback with escape codes; through the filter they would show as <U+001B>[1;31m... noise."""
        (self.tmp / "forge.json").write_text("{")
        r = self.run_forge("status", env={"PYTHON_COLORS": "1"})
        self.assertIn("JSONDecodeError", r.stderr)
        self.assertEqual(raw_control(r.stderr), [], ascii(r.stderr))
        self.assertNotIn("<U+001B>", r.stderr, ascii(r.stderr))

    def test_ordinary_output_is_unchanged(self):
        r = self.run_forge("help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("—", r.stdout.splitlines()[0])   # the banner's dash is ordinary text; its wording is not what this test is about

    def in_a_terminal(self, *argv):
        """Run python with argv in a pseudo-terminal, answer its first prompt, return everything it drew."""
        pid, fd = pty.fork()
        if pid == 0:
            os.environ["TERM"] = "xterm"; os.execv(sys.executable, [sys.executable, *argv])
        out, sent, t0 = b"", False, time.time()
        while time.time() - t0 < 15:
            ready, _, _ = select.select([fd], [], [], 0.4)
            if ready:
                try: data = os.read(fd, 4096)
                except OSError: break
                if not data: break
                out += data
            elif not sent: os.write(fd, b"y\n"); sent = True
        os.waitpid(pid, 0)
        return out

    def test_a_question_forge_asks_on_a_terminal_shows_codes_too(self):
        """On a terminal input() draws its prompt itself, not through sys.stdout: the plan's own text sits in some prompts."""
        driver = self.tmp / "ask.py"
        driver.write_text(
            "import sys\n"
            "from importlib.machinery import SourceFileLoader\n"
            "from importlib.util import module_from_spec, spec_from_loader\n"
            "loader = SourceFileLoader('forge_cli', sys.argv[1]); mod = module_from_spec(spec_from_loader('forge_cli', loader)); loader.exec_module(mod)\n"
            "mod.install_terminal_filter()\n"
            "input('step 2: \\x1b[2Jdid it work? > ')\n")
        out = self.in_a_terminal(str(driver), str(self.tmp / "bin" / "forge"))
        self.assertNotIn(b"\x1b[2J", out, ascii(out))
        self.assertIn(b"<U+001B>[2Jdid it work?", out, ascii(out))


if __name__ == "__main__":
    unittest.main()
