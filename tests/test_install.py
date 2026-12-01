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


class FailedSrtInstallTest(unittest.TestCase):
    def test_setup_continues_when_npm_fails(self):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        copy, bin_dir, repo = tmp / "forge", tmp / "bin", tmp / "app"
        copy.mkdir(); bin_dir.mkdir(); repo.mkdir()
        shutil.copy(ROOT / "install.sh", copy)
        for name in ("bin", "prompts"):
            shutil.copytree(ROOT / name, copy / name)
        (copy / "forge.json").write_text(json.dumps({"repo": "/ABSOLUTE/PATH/TO/REPO", "test_cmd": "true"}))
        for tool in ("bash", "chmod", "dirname", "grep", "git"):
            os.symlink(shutil.which(tool), bin_dir / tool)
        os.symlink(sys.executable, bin_dir / "python3")
        for name, code in (("claude", 0), ("npm", 1)):
            (bin_dir / name).write_text(f"#!/bin/sh\nexit {code}\n"); (bin_dir / name).chmod(0o755)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        # srt is not on this PATH; `read -p` takes both answers from the pipe
        r = subprocess.run(["bash", str(copy / "install.sh")], input=f"y\n{repo}\n", capture_output=True, text=True,
                           env={"PATH": str(bin_dir), "HOME": str(tmp)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("could not install", r.stdout.lower())
        self.assertEqual(json.loads((copy / "forge.json").read_text())["repo"], str(repo))


if __name__ == "__main__":
    unittest.main()
