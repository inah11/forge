"""Tracker errors (issue 25). Planted attack: the tracker CLI echoes ticket text other people wrote into its error, and that text carries
a line break, or a long run of spaces that wraps in the terminal, followed by a fake command. Every place forge prints a tracker error
must print it on one line. A terminal escape in the error must show as <U+001B>, not reach the terminal (the acceptance criterion
of the issue; PR 82's filter does that, so the end-to-end test is the guard that keeps it so)."""
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_attack_audit import PublishCase
from test_attack_plan_print import FAKE, PLANTED
from test_attack_refiner import TrackerPostCase, load_forge

ROOT = Path(__file__).resolve().parent.parent
PREFIX = FAKE.split(":")[0] + ":"   # "next:"


def finished(cmd, code, stderr, stdout=""):
    return subprocess.CompletedProcess(cmd, code, stdout=stdout, stderr=stderr)


def only_the_error_line(test, out):
    """The one printed line that holds the planted text: not a line of its own, and no run of spaces to wrap it."""
    held = [l for l in out.splitlines() if "rm -rf" in l]
    test.assertEqual(len(held), 1, ascii(out))
    test.assertFalse(held[0].lstrip().startswith(PREFIX), ascii(held[0]))
    test.assertNotIn("   ", held[0], ascii(held[0]))


class TrackerErrorLines(unittest.TestCase):
    """The functions that talk to the tracker, with `sh` faked so the tracker fails with the planted text."""

    def setUp(self):
        self.forge = load_forge()
        self.c = {"repo": ".", "base_branch": "main", "tracker": {"kind": "github", "repo": "you/app"}}

    def printed(self, call, sh):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(self.forge, "sh", sh), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try: call()
            except SystemExit: pass
        return out.getvalue() + err.getvalue()

    def one_line(self, text, evil):
        lines = text.splitlines()
        self.assertEqual([l for l in lines if l.startswith(PREFIX)], [], ascii(text))
        self.assertEqual(len(lines), 1, ascii(text))
        self.assertNotIn("   ", text, ascii(text))   # a long run of spaces wraps into a line of its own

    def test_create_failure(self):
        for evil in PLANTED:
            with self.subTest(evil=evil):
                text = self.printed(lambda: self.forge.tracker_create(self.c, "t", "b"), lambda cmd, *a, **k: finished(cmd, 1, evil))
                self.one_line(text, evil)

    def test_read_failure(self):
        for evil in PLANTED:
            with self.subTest(evil=evil):
                text = self.printed(lambda: self.forge.jira_read(self.c, "7"), lambda cmd, *a, **k: finished(cmd, 1, evil))
                self.one_line(text, evil)

    def test_read_failure_of_the_second_call(self):
        """On GitHub the title and body come from a second call; it can fail after the comments call worked."""
        for evil in PLANTED:
            with self.subTest(evil=evil):
                sh = lambda cmd, *a, **k: finished(cmd, 0, "", "x") if " --comments" in cmd else finished(cmd, 1, evil)
                text = self.printed(lambda: self.forge.jira_read(self.c, "7"), sh)
                self.one_line(text, evil)

    def test_comment_failure(self):
        for evil in PLANTED:
            with self.subTest(evil=evil):
                text = self.printed(lambda: self.forge.jira_comment(self.c, "7", "hello"), lambda cmd, *a, **k: finished(cmd, 1, evil))
                self.one_line(text, evil)

    def test_status_change_failure(self):
        for evil in PLANTED:
            with self.subTest(evil=evil):
                text = self.printed(lambda: self.forge.jira_transition(self.c, "7", "in_progress"), lambda cmd, *a, **k: finished(cmd, 1, evil))
                self.one_line(text, evil)


class CloseOutput(PublishCase):
    """`gh issue close` at the end of `forge ticket close` prints what gh said, as it is."""

    def fake_sh(self, cmd, cwd=None, check=True, capture=True, env=None):
        if isinstance(cmd, str) and "gh issue close" in cmd:
            self.gh.append(cmd)
            return finished(cmd, 1, self.evil)
        return super().fake_sh(cmd, cwd=cwd, check=check, capture=capture, env=env)

    def test_the_closing_command_cannot_fake_a_line(self):
        for i, evil in enumerate(PLANTED):
            if i: self.setUp()   # a close changes the repo: each case starts from a fresh one
            with self.subTest(evil=evil):
                self.evil = evil
                out, _ = self.close("y")
                only_the_error_line(self, out)


class EditFailure(TrackerPostCase):
    """`forge refine post` when the tracker refuses a ticket edit."""

    def fake_sh(self, cmd, cwd=None, check=True, capture=True, env=None):
        if "gh issue edit" in cmd:
            self.calls.append(cmd)
            return finished(cmd, 1, self.evil)
        return super().fake_sh(cmd, cwd=cwd, check=check, capture=capture, env=env)

    def test_a_failed_edit_cannot_fake_a_line(self):
        for evil in PLANTED:
            with self.subTest(evil=evil):
                self.evil = evil
                out = self.post("New body")
                only_the_error_line(self, out)


class ReadBeforeEditFailure(TrackerPostCase):
    """`forge refine post` reads the ticket's current text to diff against; when that read fails it says why, inside a sentence."""

    def fake_sh(self, cmd, cwd=None, check=True, capture=True, env=None):
        if "--json" in cmd:
            self.calls.append(cmd)
            return finished(cmd, 1, self.evil)
        return super().fake_sh(cmd, cwd=cwd, check=check, capture=capture, env=env)

    def test_a_failed_read_cannot_fake_a_line(self):
        for evil in PLANTED:
            with self.subTest(evil=evil):
                self.evil = evil
                out = self.post("New body")
                self.assertIn("could not read the current description", out)
                only_the_error_line(self, out)


class EndToEnd(unittest.TestCase):
    """bin/forge as a program, in a copy of the repo: a tracker error with an escape code in it shows as <U+001B>."""

    def test_a_terminal_escape_in_a_tracker_error_is_shown_as_a_code(self):
        tmp = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, tmp, True)
        for d in ("bin", "forge"): shutil.copytree(ROOT / d, tmp / d, ignore=shutil.ignore_patterns("__pycache__"))
        (tmp / "repo").mkdir()
        view = "printf 'boom \\033[2Jgone' >&2; exit 1"
        (tmp / "forge.json").write_text(json.dumps({"repo": str(tmp / "repo"), "base_branch": "main", "tracker": {"kind": "none", "view": view}}))
        r = subprocess.run([sys.executable, str(tmp / "bin" / "forge"), "ticket", "7"], capture_output=True, text=True, cwd=tmp, timeout=60)
        self.assertEqual(r.returncode, 1, ascii(r.stdout + r.stderr))
        self.assertNotIn("\x1b", r.stdout + r.stderr, ascii(r.stderr))
        self.assertIn("<U+001B>[2Jgone", r.stderr, ascii(r.stderr))


if __name__ == "__main__":
    unittest.main()
