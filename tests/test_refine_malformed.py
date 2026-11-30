"""Malformed questions in the refiner's output are ignored and counted, never a crash."""
import contextlib
import io
import json
import subprocess
from unittest import mock

from test_attack_refiner import TrackerPostCase

GOOD = {"n": 2, "to": "reporter", "question": "Which browser?", "why": "w"}
BAD = ["a bare string", 3, None, {"n": 1, "question": "no addressee"}, {"n": 3, "to": "reporter"},
       {"to": "reporter", "question": "no number"}, {"n": 4, "to": "reporter", "question": "  "},
       {"n": 5, "to": 7, "question": "addressee is not text"}]


class MalformedQuestionsTest(TrackerPostCase):
    def setUp(self):
        super().setUp()
        (self.tmp / "tickets").mkdir()
        (self.tmp / "logs").mkdir()
        (self.tmp / "tickets" / "7.md").write_text("# 7\n\nThe export button is broken.\n")
        self.forge.LOGS = self.tmp / "logs"
        self.c["repos"] = {"app": str(self.tmp / "app")}
        self.c["claude_home"] = str(self.tmp / "account")

    def store(self, questions, verdict="NOT_READY"):
        """Write refine.json as it is, bypassing forge, as an earlier run would have left it."""
        d = self.tmp / "plans" / "7"
        d.mkdir(parents=True, exist_ok=True)
        (d / "refine.json").write_text(json.dumps({"verdict": verdict, "summary": "s", "questions": questions, "proposed_edits": []}))

    def run_forge(self, args, answers=(), model_questions=None, verdict="NOT_READY"):
        """Run a forge command; when the refiner runs, it returns model_questions."""
        reply = {"result": json.dumps({"verdict": verdict, "summary": "s", "questions": model_questions})}
        model = subprocess.CompletedProcess(["claude"], 0, stdout=json.dumps(reply), stderr="")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("builtins.input", side_effect=list(answers)), \
                mock.patch.object(self.forge.subprocess, "run", return_value=model), \
                mock.patch.object(self.forge, "ledger_record", mock.Mock()), \
                mock.patch.object(self.forge, "cmd_plan", self.planned):
            self.forge.cfg = lambda: self.c
            args[0](args[1:]) if callable(args[0]) else self.forge.cmd_refine(args)
        return out.getvalue()

    def planned(self, args):
        self.fail("forge went on to plan")

    def test_post_ignores_malformed_questions_and_says_how_many(self):
        self.store(BAD + [GOOD])
        out = self.run_forge(["post", "7"], ["y"])
        self.assertIn(f"ignored {len(BAD)} malformed question(s)", out)
        sent = [l for l in self.calls if "gh issue comment" in l]
        self.assertEqual(len(sent), 1)
        self.assertIn("Which browser?", sent[0])
        self.assertNotIn("no addressee", sent[0])

    def test_questions_that_are_not_a_list_do_not_crash(self):
        for name, questions in {"null": None, "text": "Which browser?", "object": {"n": 1}}.items():
            with self.subTest(name):
                self.store(questions)
                out = self.run_forge(["post", "7"])
                self.assertIn("no reporter/platform questions left", out)
                self.run_forge(["show", "7"])

    def test_refine_run_shows_the_count(self):
        out = self.run_forge(["7"], model_questions=BAD + [GOOD])
        self.assertIn(f"ignored {len(BAD)} malformed question(s)", out)
        self.assertIn("Which browser?", out)
        self.assertIn(f"ignored {len(BAD)} malformed question(s)", self.run_forge(["show", "7"]))

    def test_direct_answer_works_beside_a_malformed_question(self):
        self.store(["a bare string", {"to": "reporter", "question": "no number"}, GOOD])
        self.run_forge(["answer", "7", "2", "Safari"])
        self.assertTrue(self.forge.load_refine(self.c, "7")["questions"][0].get("_answered"))

    def test_next_does_not_accept_ready_when_a_question_was_ignored(self):
        """An ignored question may have been a blocking one: READY is not accepted on the owner's behalf."""
        out = self.run_forge([self.forge.cmd_next, "7"], model_questions=[{"n": 1, "question": "no addressee"}], verdict="READY")
        self.assertIn("stopping", out)
        self.assertIn("forge refine accept 7", out)
        self.assertFalse(self.forge.load_refine(self.c, "7").get("_accepted"))

    def test_next_stops_even_when_valid_questions_come_with_the_ignored_one(self):
        with mock.patch.object(self.forge, "refine_answer", side_effect=AssertionError("went on to answer")):
            out = self.run_forge([self.forge.cmd_next, "7"], model_questions=[{"n": 1, "question": "no addressee"}, GOOD], verdict="READY")
        self.assertIn("stopping", out)
