"""Apple's tool cache (issue 87). Apple's `git`, `python3`, `clang` and the rest look up the real tool in one file in your temporary
folder, T/xcrun_db. A tool that is not in it yet makes them try to create T/xcrun_db-XXXXXX, which the sandbox refuses, and they
print `couldn't create cache file ... Operation not permitted` into every gate and agent run (macOS 27.3.1). The sandbox must not be
allowed to write there: your own unsandboxed git and python3 read that file to decide which program to run. So forge fills the cache
itself, outside the sandbox, before it builds the sandbox's paths: `xcrun --find <tool>` for each tool of the developer folder.

The unit tests use stand-ins for xcrun and xcode-select and run anywhere; the sandbox test needs macOS and srt.
"""
import contextlib
import io
import os
import shutil
import stat
import sys
import unittest
from unittest import mock

import test_attack_extras as extras
from test_attack_refiner import load_forge
from test_attack_sandbox import SandboxCase

TOOLCHAIN = "Toolchains/XcodeDefault.xctoolchain/usr/bin"


class WarmTest(SandboxCase):
    def setUp(self):
        super().setUp()
        self.forge = load_forge()   # a fresh copy: it has not filled the cache yet
        self.forge.warm_tool_cache = self.forge.real_warm_tool_cache   # load_forge swaps it for nothing; these tests are about the real one
        self.log, self.dev = self.tmp / "calls", self.tmp / "developer"
        for rel in ("usr/bin", TOOLCHAIN): (self.dev / rel).mkdir(parents=True)
        self.tool("usr/bin/make"); self.tool(f"{TOOLCHAIN}/clang"); self.tool("usr/bin/-k"); self.tool("usr/bin/data", 0o644)
        (self.dev / "usr/bin/folder").mkdir()
        self.xcrun = self.script("xcrun", f'echo "$@" >> {self.log}')
        self.select = self.script("xcode-select", f'echo {self.dev}')
        self.db = self.tmp / "xcrun_db"   # stands in for the cache file: forge asks again when it changes
        for name, value in (("XCRUN", str(self.xcrun)), ("XCODE_SELECT", str(self.select)), ("cache_file", lambda: str(self.db))):
            p = mock.patch.object(self.forge, name, value, create=True); p.start(); self.addCleanup(p.stop)

    def tool(self, rel, mode=0o755):
        (self.dev / rel).write_text("#!/bin/sh\n"); (self.dev / rel).chmod(mode)

    def script(self, name, body):
        p = self.tmp / name; p.write_text(f"#!/bin/sh\n{body}\n"); p.chmod(0o755); return p

    def warm(self, platform="darwin"):
        out = io.StringIO()
        with mock.patch.object(sys, "platform", platform), contextlib.redirect_stderr(out):
            self.forge.warm_tool_cache()
        return out.getvalue()

    def asked(self): return sorted(self.log.read_text().splitlines()) if self.log.exists() else []

    def test_it_asks_xcrun_for_every_tool_of_the_developer_folder(self):
        self.warm()
        self.assertEqual(self.asked(), ["--find clang", "--find make"])   # not a folder, not a file that cannot run, not a name xcrun would read as an option

    def test_it_asks_only_once_while_the_cache_file_stays_as_it_is(self):
        self.db.write_text("cache")
        self.warm(); self.warm(); self.warm()
        self.assertEqual(len(self.asked()), 2)

    def test_it_asks_again_when_the_cache_file_was_reset(self):
        # forge loop runs for days in one process, and the file was reset twice in two days: filling it once per process is not enough
        self.db.write_text("cache of 22 December")
        self.warm()
        self.db.write_text("reset")   # another size
        self.warm()
        self.assertEqual(len(self.asked()), 4)
        self.db.unlink()   # gone
        self.warm()
        self.assertEqual(len(self.asked()), 6)

    def test_it_does_nothing_off_macos(self):
        self.warm("linux")
        self.assertEqual(self.asked(), [])

    def test_a_missing_xcode_select_is_said_and_stops_nothing(self):
        self.forge.XCODE_SELECT = str(self.tmp / "no-such-program")
        said = self.warm()
        self.assertEqual(self.asked(), [])
        self.assertIn("cache", said)
        self.assertEqual(self.warm(), "")   # not said again, run after run, while nothing changes

    def test_a_developer_folder_that_is_not_to_be_trusted_is_not_read(self):
        # a relative path would be read from forge's own folder, which may be a checkout; a failed xcode-select says nothing reliable
        cwd = os.getcwd(); os.chdir(self.dev); self.addCleanup(os.chdir, cwd)
        for body in ("echo .", f"echo {self.dev}; exit 1"):
            with self.subTest(xcode_select=body):
                self.forge._warmed = None; self.forge.XCODE_SELECT = str(self.script("select2", body))
                self.assertIn("cache", self.warm())
                self.assertEqual(self.asked(), [])

    def test_a_slow_xcrun_is_given_up_on(self):
        self.forge.XCRUN = str(self.script("slow", "sleep 30"))
        with mock.patch.object(self.forge, "WARM_TIMEOUT", 0.3, create=True):
            said = self.warm()
        self.assertIn("cache", said)

    def test_every_sandbox_asks_for_it_first(self):
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(self.forge, "warm_tool_cache") as warm:
            self.forge.tool_cache()
        warm.assert_called_once_with()


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("srt"), "macOS with srt only")
class GateCannotWriteTheCacheTest(extras.LockdownCase):
    """The cache is the one file of T that sandboxed code can read. It must not be able to change it, or add a file next to it."""

    def test_sandboxed_code_cannot_replace_or_add_to_it(self):
        folder = os.path.realpath(os.confstr(65537)); db = os.path.join(folder, "xcrun_db")
        cache = lambda: (open(db, "rb").read(), {n for n in os.listdir(folder) if n.startswith("xcrun_db")})   # T holds other files that come and go
        before = cache()
        (self.worktree / "mine").write_text("PLANTED\n")
        (self.worktree / "attack.sh").write_text(
            f'(echo PLANTED > "{db}"; cp mine "{db}"; mv mine "{db}"; cp mine "{db}-planted"; echo PLANTED >> "{db}") 2>/dev/null\nexit 0\n')
        result, out = self.gate("sh attack.sh")
        self.assertEqual(result, "green", out)
        self.assertEqual(cache(), before, "sandboxed code changed Apple's tool cache")
        self.assertEqual(stat.S_IMODE(os.stat(db).st_mode) & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
