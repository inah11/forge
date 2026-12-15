import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_attack_refiner import load_forge

FORGE = Path(__file__).resolve().parent.parent / "bin" / "forge"


class CfgRepoTest(unittest.TestCase):
    def setUp(self):
        self.forge = load_forge()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.forge.CFG_PATH = self.tmp / "forge.json"
        home = mock.patch.dict(os.environ, {"HOME": str(self.tmp)})
        home.start()
        self.addCleanup(home.stop)
        for d in ("srv", "app", "explicit"):
            (self.tmp / d).mkdir()
        self.repos = {"server": {"path": "~/srv", "test_cmd": "true"}, "android": "~/app"}

    def write(self, conf):
        self.forge.CFG_PATH.write_text(json.dumps(conf))

    def test_repos_only_defaults_repo_to_first_mapped(self):
        self.write({"repos": self.repos})
        self.assertEqual(self.forge.cfg()["repo"], str(self.tmp / "srv"))

    def test_valid_repo_is_kept_even_with_repos(self):
        explicit = str(self.tmp / "explicit")
        self.write({"repo": explicit, "repos": self.repos})
        self.assertEqual(self.forge.cfg()["repo"], explicit)

    def test_missing_repo_dir_falls_back_to_first_mapped(self):
        self.write({"repo": str(self.tmp / "nope"), "repos": self.repos})
        self.assertEqual(self.forge.cfg()["repo"], str(self.tmp / "srv"))

    def test_neither_repo_nor_repos_dies_with_message(self):
        self.write({})
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            self.forge.cfg()
        self.assertIn("is not a directory", err.getvalue())

    def refused(self, ident):
        self.write({"repos": self.repos, "identity": ident})
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            self.forge.cfg()
        return err.getvalue()

    def test_the_example_identity_is_refused(self):
        # forge.example.json is copied into forge.json by install.sh; left as it is, every commit would carry it
        for ident in ({"name": "Your Name", "email": "you@example.com"}, {"name": "Me", "email": "me@Example.COM"},
                      {"name": "Sam", "email": "you@example.com "},          # a hand-edit typo
                      {"name": "Your Name", "email": "sam@work.org"}, {"name": "Your Name"}):   # one half edited
            self.assertIn("still the example", self.refused(ident), ident)

    def test_a_malformed_identity_is_a_message_not_a_traceback(self):
        for ident in ("me", ["a"], 5, {"email": 123}, {"name": ["x"]}):
            self.assertIn('"identity" must be', self.refused(ident), ident)

    def test_a_real_identity_and_none_at_all_are_kept(self):
        for ident in ({"name": "Sam", "email": "sam@work.org"}, {}, None):
            self.write({"repos": self.repos, **({} if ident is None else {"identity": ident})})
            self.assertEqual(self.forge.cfg().get("identity") or {}, ident or {})


if __name__ == "__main__":
    unittest.main()
