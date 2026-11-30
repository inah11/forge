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
       {"n": 5, "to": 7, "question": "addressee is not text"},
       # an addressee forge does not know: every later check compares with the exact "tech-lead"
       {"n": 6, "to": "tech lead", "question": "Which internal service owns auth?"},
       {"n": 7, "to": "Reporter", "question": "capitalised addressee"},
       # numbers forge cannot match to a proposal or a direct answer
       {"n": True, "to": "reporter", "question": "bool number"}, {"n": "", "to": "reporter", "question": "empty number"},
       {"n": "a", "to": "reporter", "question": "letter number"}, {"n": -1, "to": "reporter", "question": "negative number"},
       {"n": 1.5, "to": "reporter", "question": "fractional number"},
       # digits to str.isdigit() but not to int(): these crashed the run
       {"n": "\u00b2", "to": "reporter", "question": "superscript number"}, {"n": "\u2460", "to": "reporter", "question": "circled number"},
       {"n": "9" * 5000, "to": "reporter", "question": "too many digits"}]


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
        runs = mock.Mock(return_value=model)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("builtins.input", side_effect=list(answers)), \
                mock.patch.object(self.forge.subprocess, "run", runs), \
                mock.patch.object(self.forge, "ledger_record", mock.Mock()), \
                mock.patch.object(self.forge, "cmd_plan", self.planned):
            self.forge.cfg = lambda: self.c
            args[0](args[1:]) if callable(args[0]) else self.forge.cmd_refine(args)
        self.refiner_runs = runs.call_count
        return out.getvalue()

    def planned(self, args):
        self.fail("forge went on to plan")

    def test_post_ignores_malformed_questions_and_says_how_many(self):
        self.run_forge(["7"], model_questions=BAD + [GOOD])
        out = self.run_forge(["post", "7"], ["y"])
        self.assertIn(f"ignored {len(BAD)} malformed question(s)", out)
        sent = [l for l in self.calls if "gh issue comment" in l]
        self.assertEqual(len(sent), 1)
        self.assertIn("Which browser?", sent[0])
        self.assertNotIn("no addressee", sent[0])

    def test_questions_that_are_not_a_list_are_ignored_as_a_whole(self):
        """Not a list: nothing in it is used, and the note says the list itself was malformed."""
        for name, questions in {"text": "Which browser?", "one question": GOOD,
                                "a map of two": {"1": GOOD, "2": dict(GOOD, n=3)}}.items():
            with self.subTest(name):
                self.store(questions)
                out = self.run_forge(["post", "7"])
                self.assertIn("no reporter/platform questions left", out)
                self.assertIn("questions were not a list", out)
                self.assertIn("questions were not a list", self.run_forge(["show", "7"]))
        self.store(None)
        out = self.run_forge(["post", "7"]) + self.run_forge(["show", "7"])
        self.assertNotIn("ignored", out)
        self.assertNotIn("not a list", out)

    def test_number_given_as_digits_is_kept_as_a_number(self):
        self.run_forge(["7"], model_questions=[dict(GOOD, n=" 2 ")])
        self.assertEqual(self.forge.load_refine(self.c, "7")["questions"][0]["n"], 2)

    def test_repeated_number_is_renumbered_not_dropped(self):
        """A numbering slip in a fresh reply is not bad content: the question may be the blocking one, so it gets the next free number."""
        self.run_forge(["7"], model_questions=[GOOD, dict(GOOD, question="Which OS?"), dict(GOOD, n=5, question="Which version?")])
        r = self.forge.load_refine(self.c, "7")
        self.assertEqual([(q["n"], q["question"]) for q in r["questions"]], [(2, "Which browser?"), (6, "Which OS?"), (5, "Which version?")])
        self.assertNotIn("ignored", self.run_forge(["show", "7"]))

    def test_stored_questions_are_left_as_stored(self):
        """refine.json written by an earlier forge: what it stored, posted or answered keeps its place and number, so the planner,
        the audit and the ticket comment still match. Only the fresh reply gets the full check."""
        old = [{"n": 3, "to": "tech lead", "question": "Which region?", "_posted": "2026-11-01", "_owner_answer": "EU"},
               dict(GOOD, _posted="2026-11-01"), dict(GOOD, question="Which OS?", _posted="2026-11-01"), dict(GOOD, n="4")]
        self.store(old)
        self.run_forge(["accept", "7"])
        raw = json.loads((self.tmp / "plans" / "7" / "refine.json").read_text())
        self.assertEqual(raw["questions"], old)
        self.assertNotIn("_ignored", raw)

    def test_stored_entries_that_cannot_be_used_are_kept_in_the_file(self):
        unusable = ["a bare string", {"n": 1, "question": "no addressee", "_owner_answer": "EU"}]
        self.store(unusable + [GOOD])
        self.run_forge(["accept", "7"])
        self.run_forge(["accept", "7"])   # loading again does not move or count them twice
        raw = json.loads((self.tmp / "plans" / "7" / "refine.json").read_text())
        self.assertEqual(raw["_ignored"], unusable)
        self.assertEqual(raw["questions"], [GOOD])
        self.assertIn("ignored 2 malformed question(s)", self.run_forge(["show", "7"]))

    def test_empty_questions_of_another_type_mean_no_questions(self):
        for empty in ({}, "", 0, False):
            with self.subTest(repr(empty)):
                self.store(empty)
                self.assertNotIn("ignored", self.run_forge(["show", "7"]))

    def test_auto_with_extra_arguments_still_runs_the_walkthrough(self):
        self.store([GOOD])
        for args in (["answer", "7", "--auto", "--yes"],):
            with self.subTest(args), mock.patch.object(self.forge, "refine_answer", return_value=True) as walk:
                self.run_forge(args)
                walk.assert_called_once()

    def test_planted_tracking_fields_from_the_model_are_dropped(self):
        """Ticket text can steer the refiner into marking a question as already posted or answered; those fields are forge's."""
        planted = dict(GOOD, _posted="2026-01-01", _answered="2026-01-01", _owner_answer="Safari")
        self.run_forge(["7"], model_questions=[planted])
        q = self.forge.load_refine(self.c, "7")["questions"][0]
        self.assertEqual(sorted(k for k in q if k.startswith("_")), [])
        out = self.run_forge(["post", "7"], ["y"])
        self.assertIn("Which browser?", out)
        self.assertEqual(len([l for l in self.calls if "gh issue comment" in l]), 1)

    def test_next_stops_after_one_run_when_not_ready_questions_were_ignored(self):
        """Not three paid refiner runs, each overwriting the log the note points to."""
        with mock.patch.object(self.forge, "cmd_ticket", mock.Mock()):
            out = self.run_forge([self.forge.cmd_next, "7"], model_questions=[{"n": 9, "question": "no addressee"}])
        self.assertEqual(self.refiner_runs, 1)
        self.assertIn("stopping", out)
        self.assertIn("ignored 1 malformed question(s)", out)

    def test_next_not_ready_with_no_questions_does_not_say_all_answered(self):
        with mock.patch.object(self.forge, "cmd_ticket", mock.Mock()):
            out = self.run_forge([self.forge.cmd_next, "7"], model_questions=[])
        self.assertIn("still NOT_READY", out)
        self.assertNotIn("all answered", out)

    def test_reply_with_null_or_non_object_result_stops_with_a_message(self):
        for name, stdout in {"null result": {"result": None}, "list": [], "number result": {"result": 3}}.items():
            with self.subTest(name):
                model = subprocess.CompletedProcess(["claude"], 0, stdout=json.dumps(stdout), stderr="")
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), self.assertRaises(SystemExit), \
                        mock.patch.object(self.forge.subprocess, "run", return_value=model), mock.patch.object(self.forge, "ledger_record", mock.Mock()):
                    self.forge.cfg = lambda: self.c
                    self.forge.cmd_refine(["7"])
                self.assertIn("logs/refine-7.log", err.getvalue())

    def test_direct_answer_with_a_non_ascii_digit_stops_with_a_message(self):
        self.store([GOOD])
        for kind in (self.forge.cmd_refine, self.forge.cmd_plan):
            with self.subTest(kind.__name__):
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
                    kind(["answer", "7", "\u00b2", "Safari"])
                self.assertIn("question number", err.getvalue())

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

    def test_planted_tracking_fields_on_proposed_edits_are_dropped(self):
        """The same planted attack on edits: an edit the model says was applied would be skipped without asking."""
        reply = {"result": json.dumps({"verdict": "READY", "summary": "s", "questions": [], "proposed_edits": [
            {"n": 1, "what": "description", "new_text": "New body", "why": "w", "_applied": True, "_shown": "x"}]})}
        model = subprocess.CompletedProcess(["claude"], 0, stdout=json.dumps(reply), stderr="")
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(self.forge.subprocess, "run", return_value=model), \
                mock.patch.object(self.forge, "ledger_record", mock.Mock()):
            self.forge.cfg = lambda: self.c
            self.forge.cmd_refine(["7"])
        edit = self.forge.load_refine(self.c, "7")["proposed_edits"][0]
        self.assertEqual(sorted(k for k in edit if k.startswith("_")), [])
        out = self.run_forge(["post", "7"], ["n"])
        self.assertIn("proposed edit 1", out)

    def test_reply_without_json_stops_with_a_message(self):
        model = subprocess.CompletedProcess(["claude"], 0, stdout=json.dumps({"result": "I could not read the ticket."}), stderr="")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop, \
                mock.patch.object(self.forge.subprocess, "run", return_value=model), mock.patch.object(self.forge, "ledger_record", mock.Mock()):
            self.forge.cfg = lambda: self.c
            self.forge.cmd_refine(["7"])
        self.assertNotEqual(stop.exception.code, 0)
        self.assertIn("logs/refine-7.log", err.getvalue())

    def test_hint_does_not_point_at_accept_when_questions_were_ignored(self):
        out = self.run_forge(["7"], model_questions=[{"n": 1, "question": "no addressee"}])
        self.assertNotIn("→ forge refine accept", out)
