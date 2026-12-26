"""Planted attack: the refiner, the planner and the tech lead reply in a shape forge does not expect (issue 27).

Their replies are shaped by ticket text other people wrote, so they are untrusted. Whatever is malformed is ignored, counted
and shown, never a traceback; one crash came after an answer was already posted to the tracker, so the next run posted it again.
"""
import contextlib
import io
import json
import subprocess
from unittest import mock

from test_attack_refiner import TrackerPostCase

GOOD = {"n": 2, "to": "reporter", "question": "Which browser?", "why": "w"}


class MalformedOutputCase(TrackerPostCase):
    def setUp(self):
        super().setUp()
        f = self.forge
        for d in ("tickets", "logs", "plans/7"):
            (self.tmp / d).mkdir(parents=True, exist_ok=True)
        (self.tmp / "tickets" / "7.md").write_text("# 7\n\nThe export button is broken.\n")
        f.LOGS = self.tmp / "logs"; f.TASKS = self.tmp / "tasks"
        self.c["repos"] = {"app": str(self.tmp / "app")}
        self.c["claude_home"] = str(self.tmp / "account")
        self.c["models"] = {}

    def run_cmd(self, fn, *args, answers=()):
        """Run a forge function; returns (what it printed, the message it stopped with or None)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch("builtins.input", side_effect=list(answers)):
            try: fn(*args)
            except SystemExit as e: return out.getvalue(), str(e)
        return out.getvalue(), None

    def model_says(self, result):
        """subprocess.run as the model's CLI: the reply whose "result" is `result`."""
        return mock.patch.object(self.forge.subprocess, "run", mock.Mock(return_value=subprocess.CompletedProcess(
            ["claude"], 0, stdout=json.dumps({"result": result}), stderr="")))

    def quiet(self):
        return [mock.patch.object(self.forge, "ledger_record", mock.Mock()), mock.patch.object(self.forge, "decisions_context", lambda *a: "")]


class RefinerVerdictTest(MalformedOutputCase):
    def refine(self, reply, fn=None):
        with self.model_says(json.dumps(reply)), mock.patch.object(self.forge, "ledger_record", mock.Mock()):
            return self.run_cmd(fn or self.forge.cmd_refine, ["7"])

    def test_a_reply_without_a_verdict_counts_as_not_ready(self):
        out, stopped = self.refine({"summary": "s", "questions": [GOOD]})
        self.assertIsNone(stopped, out)
        r = self.forge.load_refine(self.c, "7")
        self.assertEqual(r["verdict"], "NOT_READY")
        self.assertEqual([q["n"] for q in r["questions"]], [2])   # its questions are kept
        self.assertIn("no READY/NOT_READY verdict", out)
        self.assertIn("kept as _verdict_was", out)
        self.assertNotIn("kept under _ignored", out)   # nothing was ignored: the note must not send you looking for _ignored

    def test_a_verdict_that_is_neither_ready_nor_not_ready_counts_as_not_ready(self):
        for verdict in ("MAYBE", "ready", None, 3, ["READY"], {"v": "READY"}):
            with self.subTest(verdict=verdict):
                out, stopped = self.refine({"verdict": verdict, "summary": "s", "questions": [GOOD]})
                self.assertIsNone(stopped, out)
                self.assertEqual(self.forge.load_refine(self.c, "7")["verdict"], "NOT_READY")
                self.assertIn("no READY/NOT_READY verdict", out)

    def test_a_stored_refinement_without_a_verdict_can_still_be_shown(self):
        (self.tmp / "plans" / "7" / "refine.json").write_text(json.dumps({"summary": "s", "questions": [GOOD], "proposed_edits": []}))
        out, stopped = self.run_cmd(self.forge.cmd_refine, ["show", "7"])
        self.assertIsNone(stopped, out)
        self.assertIn("NOT_READY", out)

    def test_next_does_not_accept_or_plan_when_the_verdict_is_missing(self):
        planned = mock.Mock()
        with mock.patch.object(self.forge, "cmd_ticket", mock.Mock()), mock.patch.object(self.forge, "cmd_plan", planned):
            out, stopped = self.refine({"summary": "s", "questions": []}, self.forge.cmd_next)
        self.assertIsNone(stopped, out)
        planned.assert_not_called()
        self.assertIn("stopping", out)
        self.assertFalse((self.forge.load_refine(self.c, "7") or {}).get("_accepted"))


class PlannerQuestionsTest(MalformedOutputCase):
    def store(self, questions, subtasks=()):
        """Write plan.json as an earlier run would have left it, bypassing forge."""
        (self.tmp / "plans" / "7" / "plan.json").write_text(json.dumps(
            {"title": "t", "questions": questions, "subtasks": list(subtasks), "_ticket": str(self.tmp / "tickets" / "7.md"), "_repo": "app"}))

    def questions(self):
        return self.forge.read_plan(self.c, "7")["questions"]

    def comments_sent(self):
        return [l for l in self.calls if "gh issue comment" in l]

    def test_a_question_without_a_number_gets_the_next_free_one(self):
        self.store([{"to": "tech-lead", "question": "No number"}, {"n": 2, "to": "tech-lead", "question": "Two"}])
        qs = self.questions()
        self.assertEqual(sorted(q["question"] for q in qs), ["No number", "Two"])
        self.assertEqual(sorted(q["n"] for q in qs), [2, 3])

    def test_answering_a_question_that_had_no_number_posts_once_and_records_it(self):
        self.store([{"to": "tech-lead", "question": "No number"}, {"n": 2, "to": "tech-lead", "question": "Two"}])
        out, stopped = self.run_cmd(self.forge.cmd_plan, ["answer", "7", "3", "Postgres"])
        self.assertIsNone(stopped, out)
        self.assertEqual(len(self.comments_sent()), 1)
        self.assertEqual([q["n"] for q in self.questions()], [2])   # question 3 is answered and gone

    def test_text_and_object_questions_get_different_numbers(self):
        self.store(["First, as text", {"n": 1, "to": "tech-lead", "question": "Second, as an object"}, "Third, as text"])
        qs = self.questions()
        self.assertEqual(len(qs), 3)
        self.assertEqual(len({q["n"] for q in qs}), 3)
        self.assertTrue(all(isinstance(q["n"], int) for q in qs))
        self.assertEqual(next(q for q in qs if q["question"] == "Second, as an object")["n"], 1)   # a good number is kept

    def test_a_repeated_number_is_renumbered_not_dropped(self):
        self.store([{"n": 1, "to": "tech-lead", "question": "A"}, {"n": 1, "to": "tech-lead", "question": "B"}, {"n": "1", "to": "tech-lead", "question": "C"}])
        qs = self.questions()
        self.assertEqual([q["question"] for q in qs], ["A", "B", "C"])
        self.assertEqual([q["n"] for q in qs], [1, 2, 3])   # the first keeps its number

    def test_questions_that_are_not_a_list_are_ignored_as_a_whole(self):
        for name, value in {"a string": "Which database?", "an object": {"n": 1, "question": "Which database?"}}.items():
            with self.subTest(name):
                self.store(value)
                self.assertEqual(self.questions(), [])
                out, stopped = self.run_cmd(self.forge._plan_report, "7", self.forge.read_plan(self.c, "7"), self.tmp)
                self.assertIsNone(stopped, out)
                self.assertIn("the planner's questions were not a list", out)
                self.assertNotIn("? W", out)   # not read letter by letter
                out, stopped = self.run_cmd(self.forge.cmd_plan, ["answer", "7"])
                self.assertIn("no open planner questions", out)
                md = (self.tmp / "plans" / "7" / "plan.json").read_text()
                self.assertIn("Which database?", md)   # kept in the file, not deleted

    def test_entries_without_question_text_are_ignored_and_counted(self):
        self.store([{"n": 1, "to": "tech-lead"}, 3, None, {"n": 4, "to": "tech-lead", "question": "  "}, "A real question"])
        self.assertEqual([q["question"] for q in self.questions()], ["A real question"])
        out, stopped = self.run_cmd(self.forge._plan_report, "7", self.forge.read_plan(self.c, "7"), self.tmp)
        self.assertIn("ignored 4 malformed planner question(s)", out)

    def test_plan_md_shows_the_number_to_answer_with(self):
        self.store([{"n": 5, "to": "tech-lead", "question": "Which database?"}])
        self.forge.write_plan(self.c, "7", self.forge.read_plan(self.c, "7"), self.tmp / "tickets" / "7.md")
        self.assertIn("5. [tech-lead] Which database?", (self.tmp / "plans" / "7" / "plan.md").read_text())

    def test_approve_refuses_while_questions_were_ignored_and_force_goes_ahead(self):
        sub = {"id": "a", "goal": "g", "steps": [], "complexity": "low"}
        self.store("Which database?", [sub])
        out, stopped = self.run_cmd(self.forge.cmd_plan, ["approve", "7"])
        self.assertIsNotNone(stopped, out)
        self.assertIn("forge plan revise 7", out); self.assertIn("--force", out)
        self.assertNotEqual(self.forge.read_plan(self.c, "7").get("_status"), "approved")
        out, stopped = self.run_cmd(self.forge.cmd_plan, ["approve", "7", "--force"])
        self.assertIsNone(stopped, out)
        self.assertEqual(self.forge.read_plan(self.c, "7").get("_status"), "approved")

    def test_approve_names_every_gate_force_would_pass(self):
        """One --force passes the ignored-questions stop and the not-ready stop: refusing, forge names both, not only the first."""
        self.store("Which database?", [{"id": "a", "goal": "g", "steps": [], "complexity": "low"}])
        p = self.tmp / "plans" / "7" / "plan.json"; plan = json.loads(p.read_text()); plan["ready"] = False; p.write_text(json.dumps(plan))
        out, stopped = self.run_cmd(self.forge.cmd_plan, ["approve", "7"])
        self.assertIsNotNone(stopped, out)
        self.assertIn("the planner's questions were not a list", out)
        self.assertIn("not ready", out)

    def test_the_planner_replying_without_json_stops_with_a_message(self):
        with self.model_says("sorry, I cannot do that"), mock.patch.object(self.forge, "ledger_record", mock.Mock()):
            out, stopped = self.run_cmd(self.forge.run_planner, self.c, "a ticket")
        self.assertIsNotNone(stopped, out)
        self.assertIn("planner's reply holds no JSON object", out)
        self.assertIn("logs/plan-", out)


class TechLeadProposalsTest(MalformedOutputCase):
    def ask(self, result, questions=({"n": 2, "to": "tech-lead", "question": "Which DB?"},)):
        reply = result if isinstance(result, str) else json.dumps(result)
        patches = self.quiet()
        for p in patches: p.start(); self.addCleanup(p.stop)
        with self.model_says(reply):
            out = io.StringIO(); proposals = None
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try: proposals = self.forge.techlead_answers(self.c, "7", "ticket", list(questions), str(self.tmp / "app"))
                except SystemExit as e: return None, out.getvalue(), str(e)
        return proposals, out.getvalue(), None

    def test_proposals_that_are_not_usable_are_ignored_and_counted(self):
        good = {"n": 2, "answer": "Postgres", "confidence": "high", "needs_human": False}
        bad = ["a bare string", 3, None, {"answer": "no number"}, {"n": "x", "answer": "letter"}, {"n": -1, "answer": "negative"}, {"n": True, "answer": "bool"}]
        proposals, out, stopped = self.ask({"proposals": bad + [good]})
        self.assertIsNone(stopped, out)
        self.assertEqual(list(proposals), [2])
        self.assertEqual(proposals[2]["answer"], "Postgres")
        self.assertIn(f"ignored {len(bad)} malformed tech-lead proposal(s)", out)
        self.assertIn("logs/techlead-7.log", out)

    def test_proposals_that_are_not_a_list_are_ignored_and_counted(self):
        for value in ("Postgres", {"n": 2, "answer": "Postgres"}, 3):
            with self.subTest(value=value):
                proposals, out, stopped = self.ask({"proposals": value})
                self.assertIsNone(stopped, out)
                self.assertEqual(proposals, {})
                self.assertIn("ignored 1 malformed tech-lead proposal(s)", out)

    def test_a_proposal_numbered_with_digits_matches_its_question(self):
        proposals, out, stopped = self.ask({"proposals": [{"n": "2", "answer": "Postgres"}]})
        self.assertIsNone(stopped, out)
        self.assertEqual(proposals[2]["answer"], "Postgres")

    def test_the_first_proposal_for_a_number_wins(self):
        proposals, out, stopped = self.ask({"proposals": [{"n": 2, "answer": "first"}, {"n": 2, "answer": "second"}]})
        self.assertEqual(proposals[2]["answer"], "first")

    def test_a_reply_without_json_stops_with_a_message(self):
        proposals, out, stopped = self.ask("sorry, I cannot do that")
        self.assertIsNotNone(stopped, out)
        self.assertIn("tech lead's reply holds no JSON object", out)
        self.assertIn("logs/techlead-7.log", out)


if __name__ == "__main__":
    import unittest
    unittest.main()
