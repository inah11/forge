"""Plain `mktemp` in sandboxed commands on macOS (issue 40).

Apple's mktemp, with no template or with -t, builds its path from the per-user temporary folder and ignores TMPDIR. The sandbox
does not open that folder, so a test script's `mktemp` failed with "Operation not permitted" for a reason that had nothing to do
with the code under test. A small mktemp first on PATH, readable and not writable by sandboxed code, points those calls at the
run's own TMPDIR and leaves every call that names a template or a folder as the script wrote it. No shared folder is opened.
"""
import os
import shlex
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_attack_sandbox import SandboxCase

MAC = sys.platform == "darwin"


@unittest.skipUnless(MAC and shutil.which("srt"), "macOS with srt (the sandbox runtime)")
class GateMktempTest(SandboxCase):
    def run_script(self, body):
        (self.worktree / "t.sh").write_text(body)
        status, text = self.gate("sh t.sh")[:2]
        return status, [l for l in text.splitlines() if l.strip()]

    def test_plain_forms_land_in_the_runs_own_tmpdir(self):
        status, lines = self.run_script('echo "$TMPDIR"; mktemp; mktemp -d; mktemp -t pre; mktemp -q; env mktemp\n')
        self.assertEqual(status, "green", lines)
        tmpdir, made = lines[0], lines[1:]
        self.assertEqual(len(made), 5, lines)
        for path in made: self.assertTrue(path.startswith(tmpdir.rstrip("/") + "/"), (path, tmpdir))

    def test_the_long_forms_of_the_options_land_there_too(self):
        status, lines = self.run_script('echo "$TMPDIR"; mktemp --directory; mktemp --quiet; mktemp --dry-run; mktemp --tmpdir\n')
        self.assertEqual(status, "green", lines)
        tmpdir, made = lines[0], lines[1:]
        self.assertEqual(len(made), 4, lines)
        for path in made: self.assertTrue(path.startswith(tmpdir.rstrip("/") + "/"), (path, tmpdir))

    def test_a_long_option_before_a_template_keeps_the_template(self):
        status, lines = self.run_script('echo "$PWD"; mktemp --quiet "$PWD/keep.XXXXXX"; mktemp --directory rel.XXXXXX; mktemp --dry-run "$PWD/dry.XXXXXX"\n')
        self.assertEqual(status, "green", lines)
        pwd, absolute, relative, dry = lines
        self.assertTrue(absolute.startswith(pwd + "/keep."), lines)
        self.assertTrue(relative.startswith("rel.") and "/" not in relative, lines)
        self.assertTrue(dry.startswith(pwd + "/dry."), lines)

    def test_a_template_or_a_folder_of_the_scripts_own_is_kept(self):
        status, lines = self.run_script('echo "$PWD"; mktemp "$PWD/keep.XXXXXX"; mktemp rel.XXXXXX; mktemp -p "$PWD"; mktemp -d "$PWD/dir.XXXXXX"\n')
        self.assertEqual(status, "green", lines)
        pwd, absolute, relative, own_folder, directory = lines
        self.assertTrue(absolute.startswith(pwd + "/keep."), lines)
        self.assertTrue(relative.startswith("rel.") and "/" not in relative, lines)   # still made in the current folder
        self.assertTrue(own_folder.startswith(pwd + "/"), lines)
        self.assertTrue(directory.startswith(pwd + "/dir."), lines)

    def test_another_mktemp_on_path_gets_the_call_as_written(self):
        # GNU's mktemp (Homebrew's gnubin, Nix) uses TMPDIR itself and knows options Apple's does not (--suffix)
        status, lines = self.run_script(
            'mkdir gnu; printf \'#!/bin/sh\\necho "gnu:$*"\\n\' > gnu/mktemp; chmod +x gnu/mktemp\n'
            'w=$(dirname "$(command -v mktemp)"); PATH="$w:$PWD/gnu:$w:$PATH"\n'
            'mktemp; mktemp --suffix=.json; mktemp -t foo.XXXXXX; mktemp -d\n')
        self.assertEqual(status, "green", lines)
        self.assertEqual(lines, ["gnu:", "gnu:--suffix=.json", "gnu:-t foo.XXXXXX", "gnu:-d"])

    def test_without_a_tmpdir_a_call_runs_as_written(self):
        status, text = self.gate("env TMPDIR= mktemp")[:2]
        self.assertNotEqual(status, "green")
        self.assertIn("/var/folders", text)   # the per-user folder, as before; not a made-up path at the root

    def test_the_per_user_folder_stays_closed(self):
        status, text = self.gate("/usr/bin/mktemp -t pre")[:2]
        self.assertNotEqual(status, "green")
        self.assertIn("Operation not permitted", text)

    def test_sandboxed_code_cannot_change_the_wrapper(self):
        status, lines = self.run_script('d=$(dirname "$(command -v mktemp)"); echo "$d"; echo "exit 0" >> "$d/mktemp"\n')
        self.assertEqual(lines[0], str(self.forge.sandbox_dir() / "bin"))   # the wrapper is the mktemp the script gets
        self.assertNotEqual(status, "green")   # and it is read-only to the script


class AgentMktempTest(SandboxCase):
    def bin(self):
        return str(self.forge.sandbox_dir() / "bin")

    def env_file(self):
        f = self.forge
        return Path(f.sandbox_env_file(self.c, f.agent_home(self.c, str(self.worktree)))).read_text()

    @unittest.skipUnless(MAC, "macOS only")
    def test_agents_commands_get_the_wrapper_first_on_path(self):
        lines = [l for l in self.env_file().splitlines() if l.startswith("export PATH=")]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(self.bin(), lines[0])
        self.assertLess(lines[0].index(self.bin()), lines[0].index("$PATH"))   # in front, so it is the mktemp that is found
        self.assertTrue(os.access(Path(self.bin()) / "mktemp", os.X_OK))

    @unittest.skipUnless(MAC, "macOS only")
    def test_agents_may_read_the_wrapper_and_not_write_it(self):
        fs = self.forge.agent_settings(self.c, self.tmp / "none.json", str(self.worktree))["sandbox"]["filesystem"]
        self.assertTrue(any(Path(p) == Path(self.bin()) for p in fs["allowRead"]), fs["allowRead"])
        self.assertEqual([p for p in fs["allowWrite"] if Path(self.bin()).is_relative_to(p) or Path(p).is_relative_to(self.bin())], [])

    def test_other_systems_get_no_wrapper(self):
        with mock.patch.object(self.forge.sys, "platform", "linux"):
            self.assertNotIn(self.bin(), self.env_file())


if __name__ == "__main__":
    unittest.main()
