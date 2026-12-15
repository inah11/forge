"""The installer finishes setting forge up even when installing the sandbox runtime fails."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def fake_path(bin_dir):
    """A PATH with python3, claude, a failing npm and no srt."""
    for tool in ("bash", "chmod", "cp", "dirname", "grep", "git"):
        os.symlink(shutil.which(tool), bin_dir / tool)
    os.symlink(sys.executable, bin_dir / "python3")
    for name, code in (("claude", 0), ("npm", 1)):
        (bin_dir / name).write_text(f"#!/bin/sh\nexit {code}\n"); (bin_dir / name).chmod(0o755)


class InstallWithoutSrtTest(unittest.TestCase):
    def install(self, repo_line, answers):
        """Run a copy of the installer on a PATH without srt, where npm fails."""
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        copy, bin_dir, repo = tmp / "forge", tmp / "bin", tmp / "app"
        copy.mkdir(); bin_dir.mkdir(); repo.mkdir()
        shutil.copy(ROOT / "install.sh", copy)
        for name in ("bin", "prompts"):
            shutil.copytree(ROOT / name, copy / name)
        (copy / "forge.json").write_text(json.dumps({"repo": repo_line or str(repo), "test_cmd": "true"}))
        fake_path(bin_dir)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        r = subprocess.run(["bash", str(copy / "install.sh")], input=answers.replace("REPO", str(repo)), capture_output=True, text=True,
                           env={"PATH": str(bin_dir), "HOME": str(tmp)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r, json.loads((copy / "forge.json").read_text()), repo

    def test_setup_continues_when_npm_fails(self):
        r, conf, repo = self.install("/ABSOLUTE/PATH/TO/REPO", "y\nREPO\n")
        self.assertIn("could not install", r.stdout.lower())
        self.assertEqual(conf["repo"], str(repo))

    def test_setup_finishes_with_nobody_to_answer(self):
        r, _, _ = self.install(None, "")
        self.assertIn("srt is not installed", r.stdout)
        self.assertNotIn("could not install", r.stdout.lower())   # no answer is a no
        self.assertIn("Add to your shell profile", r.stdout)


class FreshCloneTest(unittest.TestCase):
    def test_creates_the_config_and_says_what_to_edit(self):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        copy, bin_dir, repo = tmp / "forge", tmp / "bin", tmp / "app"
        copy.mkdir(); bin_dir.mkdir(); repo.mkdir()
        for name in ("install.sh", "forge.example.json"):
            shutil.copy(ROOT / name, copy / name)
        for name in ("bin", "prompts"):
            shutil.copytree(ROOT / name, copy / name)
        fake_path(bin_dir)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)

        def install():
            r = subprocess.run(["bash", str(copy / "install.sh")], input="", capture_output=True, text=True,
                               env={"PATH": str(bin_dir), "HOME": str(tmp)})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return r.stdout

        out = install()
        self.assertEqual((copy / "forge.json").read_text(), (ROOT / "forge.example.json").read_text())
        self.assertIn("Edit " + str(copy / "forge.json"), out)

        conf = json.loads((copy / "forge.json").read_text())
        conf["repos"] = {"app": {"path": str(repo), "test_cmd": "true"}}
        conf["tracker"] = {"kind": "none"}
        conf["identity"] = {"name": "Sam", "email": "sam@work.org"}   # the example one is refused (#47)
        conf["plans_dir"] = str(tmp / "plans")
        (copy / "forge.json").write_text(json.dumps(conf))

        out = install()
        self.assertEqual(json.loads((copy / "forge.json").read_text()), conf)   # an edited config is left alone
        self.assertIn("forge next", out)
        self.assertNotIn("tickets/example.md", out)


if __name__ == "__main__":
    unittest.main()
