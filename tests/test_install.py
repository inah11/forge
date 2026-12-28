"""The installer finishes setting forge up even when installing the sandbox runtime fails, asks about it once, and has no other prompt."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRT_QUESTION = "forge runs agents and tests sandboxed"   # read -p shows its prompt only on a terminal; this line is always printed


def fake_path(bin_dir):
    """A PATH with python3, claude, a failing npm and no srt."""
    for tool in ("bash", "chmod", "cp", "dirname", "grep", "git"):
        os.symlink(shutil.which(tool), bin_dir / tool)
    os.symlink(sys.executable, bin_dir / "python3")
    for name, code in (("claude", 0), ("npm", 1)):
        (bin_dir / name).write_text(f"#!/bin/sh\nexit {code}\n"); (bin_dir / name).chmod(0o755)


class InstallWithoutSrtTest(unittest.TestCase):
    def install(self, answers, extra=None):
        """Run a copy of the installer on a PATH without srt, where npm fails, with an ordinary config."""
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        copy, bin_dir, repo = tmp / "forge", tmp / "bin", tmp / "app"
        copy.mkdir(); bin_dir.mkdir(); repo.mkdir()
        shutil.copy(ROOT / "install.sh", copy)
        for name in ("bin", "prompts"):
            shutil.copytree(ROOT / name, copy / name)
        conf = {"repos": {"app": {"path": str(repo), "test_cmd": "true"}}, "tracker": {"kind": "none"}, **(extra or {})}
        (copy / "forge.json").write_text(json.dumps(conf))
        fake_path(bin_dir)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        r = subprocess.run(["bash", str(copy / "install.sh")], input=answers, capture_output=True, text=True,
                           env={"PATH": str(bin_dir), "HOME": str(tmp)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r, conf, json.loads((copy / "forge.json").read_text())

    def test_setup_continues_when_npm_fails(self):
        r, _, _ = self.install("y\n")
        self.assertIn("could not install", r.stdout.lower())
        self.assertIn("Add to your shell profile", r.stdout)

    def test_setup_finishes_with_nobody_to_answer(self):
        r, _, _ = self.install("")
        self.assertIn("srt is not installed", r.stdout)
        self.assertNotIn("could not install", r.stdout.lower())   # no answer is a no
        self.assertIn("Add to your shell profile", r.stdout)

    def test_there_is_no_prompt_for_a_repo_path(self):
        # a config naming the old placeholder used to be asked for a path, and written back under the old `repo` key
        r, conf, after = self.install("n\n/somewhere/else\n", extra={"note": "/ABSOLUTE/PATH/TO/REPO"})
        self.assertEqual(after, conf)
        self.assertNotIn("Absolute path", r.stdout)


class FreshCloneTest(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.tmp, self.copy, self.bin_dir, self.repo = tmp, tmp / "forge", tmp / "bin", tmp / "app"
        self.copy.mkdir(); self.bin_dir.mkdir(); self.repo.mkdir()
        for name in ("install.sh", "forge.example.json"):
            shutil.copy(ROOT / name, self.copy / name)
        for name in ("bin", "prompts"):
            shutil.copytree(ROOT / name, self.copy / name)
        fake_path(self.bin_dir)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def install(self, code=0):
        r = subprocess.run(["bash", str(self.copy / "install.sh")], input="", capture_output=True, text=True,
                           env={"PATH": str(self.bin_dir), "HOME": str(self.tmp)})
        if code == 0: self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        else: self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_creates_the_config_and_says_what_to_edit(self):
        out = self.install()
        self.assertEqual((self.copy / "forge.json").read_text(), (ROOT / "forge.example.json").read_text())
        self.assertIn("Edit " + str(self.copy / "forge.json"), out)

        conf = json.loads((self.copy / "forge.json").read_text())
        conf["repos"] = {"app": {"path": str(self.repo), "test_cmd": "true"}}
        conf["tracker"] = {"kind": "none"}
        conf["identity"] = {"name": "Sam", "email": "sam@work.org"}   # the example one is refused (#47)
        conf["plans_dir"] = str(self.tmp / "plans")
        (self.copy / "forge.json").write_text(json.dumps(conf))

        out = self.install()
        self.assertEqual(json.loads((self.copy / "forge.json").read_text()), conf)   # an edited config is left alone
        self.assertIn("forge next", out)
        self.assertNotIn("tickets/example.md", out)

    def test_the_two_documented_runs_ask_about_srt_once_on_the_second(self):
        first = self.install()
        self.assertEqual(first.count(SRT_QUESTION), 0, first)
        conf = json.loads((self.copy / "forge.json").read_text())
        conf["repos"] = {"app": {"path": str(self.repo), "test_cmd": "true"}}
        conf["tracker"] = {"kind": "none"}
        conf["identity"] = {"name": "Sam", "email": "sam@work.org"}
        conf["plans_dir"] = str(self.tmp / "plans")
        (self.copy / "forge.json").write_text(json.dumps(conf))
        second = self.install()
        self.assertEqual(second.count(SRT_QUESTION), 1, second)

    def test_a_second_run_with_the_config_unedited_fails_without_the_success_hint(self):
        self.install()
        again = self.install(code=1)
        self.assertNotIn("Then:", again); self.assertNotIn("forge login", again)
        self.assertNotIn("Add to your shell profile", again)
        self.assertEqual(again.count(SRT_QUESTION), 0, again)   # it did not get through setup, so a retry is not asked again
        self.assertEqual((self.copy / "forge.json").read_text(), (ROOT / "forge.example.json").read_text())


if __name__ == "__main__":
    unittest.main()
