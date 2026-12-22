"""The tech lead's web tools (issue 31). The sandbox's domain list limits commands, not the tools WebSearch and WebFetch, and the tech lead
reads ticket text other people wrote: a planted instruction in it could make the agent fetch any URL. So the tech lead gets those two
tools only when forge.json sets "tech_lead_web": true (anything else, a string or 1 included, keeps them off), with isolation on or off,
and `forge status` and `forge doctor` warn while it is on. `techlead_answers` runs for real here; only the `claude` call is faked."""
import contextlib
import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_attack_extras import LockdownCase, flag

WEB = ("WebSearch", "WebFetch")
PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "tech-lead.md"


class TechLeadTools(LockdownCase):
    def setUp(self):
        super().setUp()
        self.forge.LOGS = self.root / "logs"; self.forge.LOGS.mkdir()
        self.sent = []
        real_run = subprocess.run

        def run(cmd, *a, **k):
            if isinstance(cmd, list) and cmd[:1] == ["claude"]:
                self.sent.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"result": '{"proposals": []}'}), stderr="")
            return real_run(cmd, *a, **k)
        for p in (mock.patch.object(self.forge.subprocess, "run", run), mock.patch.object(self.forge, "ledger_record", mock.Mock())):
            p.start(); self.addCleanup(p.stop)

    def command_sent(self, **config):
        """The `claude` command the tech lead runs with when answering questions, for forge.json holding `config`."""
        self.c.update(config); self.sent.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            self.forge.techlead_answers(self.c, "7", "a ticket", [{"n": 1, "to": "tech-lead", "question": "q"}], str(self.repo))
        self.assertEqual(len(self.sent), 1, self.sent)
        return self.sent[0]

    def tools_in(self, cmd):
        return [t for flg in ("--tools", "--allowedTools") for t in flag(cmd, flg).split(",") if t in WEB]

    def test_no_web_tools_unless_you_ask(self):
        for isolation in ("sandbox", "off"):
            with self.subTest(isolation=isolation):
                self.assertEqual(self.tools_in(self.command_sent(isolation=isolation)), [])

    def test_only_true_turns_the_web_tools_on(self):
        for isolation in ("sandbox", "off"):
            with self.subTest(isolation=isolation, value=True):
                self.assertEqual(sorted(self.tools_in(self.command_sent(isolation=isolation, tech_lead_web=True))), sorted(WEB + WEB))
        for value in (False, "true", "yes", 1, None):
            with self.subTest(value=value):
                self.assertEqual(self.tools_in(self.command_sent(tech_lead_web=value)), [])

    def test_the_other_tools_stay(self):
        cmd = self.command_sent()
        self.assertEqual(flag(cmd, "--tools"), "Read,Glob,Grep,LS")


class Warnings(LockdownCase):
    def checks(self):
        version = subprocess.CompletedProcess([], 0, self.forge.SRT_VERSION, "")   # srt itself need not be installed
        with mock.patch.object(self.forge, "srt_problem", lambda: ""), mock.patch.object(self.forge.subprocess, "run", return_value=version):
            return self.forge.DOCTOR_CHECKS["sandbox"](self.c, {})

    def status(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.forge.cmd_status([])
        return out.getvalue()

    def test_doctor_and_status_warn_while_it_is_on(self):
        self.c["tech_lead_web"] = True
        checks = self.checks()
        self.assertTrue(any(ok and "warning: tech_lead_web" in what for ok, what, _ in checks), checks)
        self.assertTrue(all(ok for ok, _, _ in checks), checks)
        self.assertIn("tech_lead_web", self.status())

    def test_no_warning_while_it_is_off(self):
        for value in (False, "true", 1, None):
            with self.subTest(value=value):
                self.c["tech_lead_web"] = value
                self.assertFalse(any("tech_lead_web" in what for _, what, _ in self.checks()))
                self.assertNotIn("tech_lead_web", self.status())


class Prompt(unittest.TestCase):
    def test_the_tech_lead_is_told_what_to_do_without_web_tools(self):
        text = PROMPT.read_text()
        self.assertIn("if you have them", text)
        self.assertIn("needs_human", text)


if __name__ == "__main__":
    unittest.main()
