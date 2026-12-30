"""A tracker with no comment command: questions and answers still reach the agents (issue 26).

forge posts the refiner's questions and the tech lead's and owner's answers to the tracker, and the next refiner or planner reads them
back from there. With tracker kind "none" (or any without a comment command) nothing was posted, so the answer was marked answered
and no agent ever read it. forge keeps those comments itself, in plans/KEY/comments.md, and hands them to the agents with the ticket.
"""
import json
import subprocess
from unittest import mock

import test_attack_malformed_output as base

ANSWER = "Firefox and Chrome, latest two versions"
PLANNER_ANSWER = "tags are kebab-case, at most 20 characters"
QUESTION = {"n": 1, "to": "reporter", "question": "Which browsers?", "why": "w"}
READY = {"verdict": "READY", "summary": "s", "questions": []}


class NoCommentCase(base.MalformedOutputCase):
    tracker = {"kind": "none"}

    def setUp(self):
        super().setUp()
        self.c["tracker"] = dict(self.tracker)
        self.inputs = []   # what each agent was sent, in order
        self.replies = []

    def comments_file(self):
        return self.tmp / "plans" / "7" / "comments.md"

    def kept(self):
        p = self.comments_file()
        return p.read_text() if p.exists() else ""

    def agents(self, *replies):
        """subprocess.run as the model's CLI: records each input and answers from the list, in order."""
        queue = [json.dumps({"result": json.dumps(r)}) for r in replies]

        def run(cmd, *a, **k):
            self.inputs.append(k.get("input") or "")
            return subprocess.CompletedProcess(cmd, 0, stdout=queue.pop(0), stderr="")
        return mock.patch.object(self.forge.subprocess, "run", run)

    def tolerant(self, fn, *args, **kw):
        """run_cmd, but a crash is returned as text, so a missing feature shows as a failed assertion."""
        try: return self.run_cmd(fn, *args, **kw)
        except Exception as e: return "", f"{type(e).__name__}: {e}"

    def store_refinement(self, *questions, **extra):
        self.forge.save_refine(self.c, "7", {"verdict": "NOT_READY", "summary": "s", "questions": list(questions), **extra})

    def refine_again(self, reply=READY):
        with self.agents(reply), mock.patch.object(self.forge, "ledger_record", mock.Mock()):
            out, stopped = self.run_cmd(self.forge.cmd_refine, ["7"])
        self.assertIsNone(stopped, out)
        return self.inputs[-1]


class RefinementAnswersReachTheRefinerTest(NoCommentCase):
    def test_a_direct_answer_is_in_the_next_refiner_run(self):
        self.store_refinement(dict(QUESTION))
        out, stopped = self.run_cmd(self.forge.cmd_refine, ["answer", "7", "1", ANSWER])
        self.assertIsNone(stopped, out)
        self.assertIn(ANSWER, self.refine_again())

    def test_the_tech_leads_answer_is_in_the_next_refiner_run(self):
        self.store_refinement(dict(QUESTION))
        lead = {"proposals": [{"n": 1, "answer": ANSWER, "evidence": "e", "confidence": "high"}]}
        with self.agents(lead), mock.patch.object(self.forge, "ledger_record", mock.Mock()), mock.patch.object(self.forge, "decisions_context", lambda *a: ""):
            out, stopped = self.run_cmd(self.forge.refine_answer, self.c, "7", True)
        self.assertIsNone(stopped, out)
        self.assertIn(ANSWER, self.refine_again())

    def test_the_questions_the_refiner_asked_are_kept_when_there_is_nowhere_to_post_them(self):
        self.store_refinement(dict(QUESTION))
        out, stopped = self.run_cmd(self.forge.cmd_refine, ["post", "7"])
        self.assertIsNone(stopped, out)
        self.assertTrue(self.forge.load_refine(self.c, "7")["questions"][0].get("_posted"), out)
        self.assertIn("Which browsers?", self.refine_again())

    def test_an_answer_is_in_the_next_tech_lead_run_too(self):
        self.store_refinement(dict(QUESTION), {"n": 2, "to": "reporter", "question": "Which OS?", "why": "w"})
        self.run_cmd(self.forge.cmd_refine, ["answer", "7", "1", ANSWER])
        with self.agents({"proposals": []}), mock.patch.object(self.forge, "ledger_record", mock.Mock()), mock.patch.object(self.forge, "decisions_context", lambda *a: ""):
            self.run_cmd(self.forge.refine_answer, self.c, "7", False, answers=["h"])
        self.assertTrue(self.inputs and ANSWER in self.inputs[-1], self.inputs)


class PlannerAnswersReachThePlannerTest(NoCommentCase):
    def store_plan(self):
        (self.tmp / "plans" / "7" / "plan.json").write_text(json.dumps(
            {"title": "t", "ready": False, "questions": [{"n": 1, "to": "owner", "question": "Which tag format?"}], "subtasks": [],
             "_ticket": str(self.tmp / "tickets" / "7.md"), "_repo": "app"}))

    def revise(self, *extra):
        seen = []
        new = {"title": "t", "questions": [], "subtasks": []}

        def planner(c, ticket_text, prev=None, feedback=None, repo=None):
            seen.append(f"{ticket_text}\n{feedback or ''}"); return dict(new)
        with mock.patch.object(self.forge, "run_planner", planner):
            out, stopped = self.tolerant(self.forge.cmd_plan, ["revise", "7", *extra])
        return seen, out, stopped

    def answer_then_revise(self):
        self.store_plan()
        out, stopped = self.run_cmd(self.forge.cmd_plan, ["answer", "7", "1", PLANNER_ANSWER])
        self.assertIsNone(stopped, out)
        seen, out, stopped = self.revise()
        self.assertTrue(seen and PLANNER_ANSWER in seen[0], f"the planner was sent {seen}; stopped: {stopped}; {out}")
        seen2, out2, stopped2 = self.revise()   # nothing new since: the answer is not sent twice
        self.assertEqual(seen2, [], seen2)

    def test_a_direct_answer_reaches_the_planner_through_plan_revise(self):
        self.answer_then_revise()

    def test_it_does_too_when_the_tracker_has_a_comment_command(self):
        self.c["tracker"] = {"kind": "github", "repo": "you/app"}
        self.answer_then_revise()

    def test_a_direct_answer_is_not_lost_when_the_tech_lead_answers_the_rest(self):
        self.c["tracker"] = {"kind": "github", "repo": "you/app"}   # with no comment command it also arrives through comments.md
        (self.tmp / "plans" / "7" / "plan.json").write_text(json.dumps(
            {"title": "t", "ready": False, "subtasks": [], "_ticket": str(self.tmp / "tickets" / "7.md"), "_repo": "app",
             "questions": [{"n": 1, "to": "owner", "question": "Which tag format?"}, {"n": 2, "to": "tech-lead", "question": "Which DB?"}]}))
        out, stopped = self.run_cmd(self.forge.cmd_plan, ["answer", "7", "1", PLANNER_ANSWER])
        self.assertIsNone(stopped, out)
        seen = []

        def planner(c, ticket_text, prev=None, feedback=None, repo=None):
            seen.append(f"{ticket_text}\n{feedback or ''}"); return {"title": "t", "questions": [], "subtasks": []}
        lead = {"proposals": [{"n": 2, "answer": "Postgres", "evidence": "e", "confidence": "high"}]}
        with self.agents(lead), mock.patch.object(self.forge, "ledger_record", mock.Mock()), mock.patch.object(self.forge, "decisions_context", lambda *a: ""), \
                mock.patch.object(self.forge, "run_planner", planner):
            out, stopped = self.tolerant(self.forge.plan_answer, self.c, "7", True)
        self.assertTrue(seen and PLANNER_ANSWER in seen[0] and "Postgres" in seen[0], f"{seen} {stopped} {out}")
        seen2, _, _ = self.revise()   # sent with the tech lead's answers: not again
        self.assertEqual(seen2, [])

    def test_plan_revise_with_nothing_to_send_and_no_feedback_says_why(self):
        self.store_plan()
        seen, out, stopped = self.revise()
        self.assertEqual(seen, [])
        self.assertIn("nothing to revise", (stopped or "") + out)


class ForgeNextWithoutATrackerTest(NoCommentCase):
    KEY = "ABC-7"   # a tracker of kind none takes keys that start with a letter

    def test_next_goes_from_refine_to_an_approvable_plan(self):
        (self.tmp / "tickets" / f"{self.KEY}.md").write_text("# ABC-7\n\nThe export button is broken.\n")
        asks = {"verdict": "NOT_READY", "summary": "s", "questions": [dict(QUESTION)]}
        lead = {"proposals": [{"n": 1, "answer": ANSWER, "evidence": "e", "confidence": "high"}]}
        plan = {"title": "t", "ready": True, "questions": [], "subtasks": [{"id": "a", "goal": "g", "steps": [], "complexity": "low"}]}
        with self.agents(asks, lead, READY), mock.patch.object(self.forge, "ledger_record", mock.Mock()), \
                mock.patch.object(self.forge, "decisions_context", lambda *a: ""), mock.patch.object(self.forge, "run_planner", lambda *a, **k: dict(plan)):
            out, stopped = self.tolerant(self.forge.cmd_next, [self.KEY, "--auto"])
        self.assertIsNone(stopped, out)
        self.assertIn(f"forge plan approve {self.KEY}", out)
        self.assertEqual(len(self.inputs), 3, self.inputs)
        self.assertIn(ANSWER, self.inputs[2])   # the second refiner run reads the answer


class EveryAgentThatReadsTheTicketGetsWhatWasKeptTest(NoCommentCase):
    KEPT = "Which browsers? Firefox and Chrome"

    def planner_inputs(self, fn, *args, key="7"):
        seen = []

        def planner(c, ticket_text, prev=None, feedback=None, repo=None):
            seen.append(ticket_text)
            return {"title": "t", "ready": True, "questions": [], "subtasks": [{"id": "fix", "goal": "g", "steps": [], "complexity": "low"}]}
        self.forge.keep_comment(self.c, key, self.KEPT)
        with mock.patch.object(self.forge, "run_planner", planner):
            out, stopped = self.tolerant(fn, *args)
        return seen, out, stopped

    def stored_plan(self, key="7", **extra):
        (self.tmp / "plans" / key).mkdir(exist_ok=True)
        (self.tmp / "plans" / key / "plan.json").write_text(json.dumps(
            {"title": "t", "questions": [], "subtasks": [{"id": "old", "goal": "g"}], "_ticket": str(self.tmp / "tickets" / f"{key}.md"), "_repo": "app", **extra}))

    def test_the_first_plan_gets_it(self):
        (self.tmp / "tickets" / "ABC-7.md").write_text("# ABC-7\n\nThe export button is broken.\n")
        (self.tmp / "plans" / "ABC-7").mkdir()
        self.forge.save_refine(self.c, "ABC-7", {**READY, "_accepted": True})
        seen, out, stopped = self.planner_inputs(self.forge.cmd_plan, ["ABC-7"], key="ABC-7")
        self.assertTrue(seen and self.KEPT in seen[0], f"{seen} {stopped} {out}")

    def test_revise_gets_it(self):
        self.stored_plan()
        seen, out, stopped = self.planner_inputs(self.forge.cmd_plan, ["revise", "7", "shorter please"])
        self.assertTrue(seen and self.KEPT in seen[0], f"{seen} {stopped} {out}")

    def test_extend_gets_it(self):
        self.stored_plan(_status="approved")
        seen, out, stopped = self.planner_inputs(self.forge.cmd_plan, ["extend", "7", "the button still fails"])
        self.assertTrue(seen and self.KEPT in seen[0], f"{seen} {stopped} {out}")

    def test_the_tech_lead_answering_the_planners_questions_gets_it(self):
        self.stored_plan(questions=[{"n": 1, "to": "tech-lead", "question": "Which DB?"}])
        self.forge.keep_comment(self.c, "7", self.KEPT)
        with self.agents({"proposals": []}), mock.patch.object(self.forge, "ledger_record", mock.Mock()), mock.patch.object(self.forge, "decisions_context", lambda *a: ""):
            out, stopped = self.run_cmd(self.forge.plan_answer, self.c, "7", False)
        self.assertTrue(self.inputs and self.KEPT in self.inputs[-1], self.inputs)

    def test_next_does_not_re_read_the_ticket_after_a_planner_answer_either(self):
        key = "ABC-7"
        (self.tmp / "tickets" / f"{key}.md").write_text("# ABC-7\n\nThe export button is broken.\n")
        (self.tmp / "plans" / key).mkdir()
        self.forge.save_refine(self.c, key, {**READY, "_accepted": True})
        asks = {"title": "t", "ready": False, "questions": [{"n": 1, "to": "tech-lead", "question": "Which DB?"}], "subtasks": []}
        done = {"title": "t", "ready": True, "questions": [], "subtasks": [{"id": "a", "goal": "g", "steps": [], "complexity": "low"}]}
        replies = [dict(asks), dict(done)]
        lead = {"proposals": [{"n": 1, "answer": "Postgres", "evidence": "e", "confidence": "high"}]}
        with self.agents(lead), mock.patch.object(self.forge, "ledger_record", mock.Mock()), mock.patch.object(self.forge, "decisions_context", lambda *a: ""), \
                mock.patch.object(self.forge, "run_planner", lambda *a, **k: replies.pop(0)):
            out, stopped = self.tolerant(self.forge.cmd_next, [key, "--auto"])
        self.assertIsNone(stopped, out)
        self.assertIn(f"forge plan approve {key}", out)


class WhatIsKeptIsRedactedLikeWhatWouldHaveBeenPostedTest(NoCommentCase):
    def test_a_redacted_term_is_not_kept(self):
        self.c["redact"] = {"acme": "the client"}
        self.store_refinement(dict(QUESTION))
        out, stopped = self.run_cmd(self.forge.cmd_refine, ["answer", "7", "1", "Acme uses Firefox"])
        self.assertIsNone(stopped, out)
        self.assertIn("the client uses Firefox", self.kept()); self.assertNotIn("Acme", self.kept())


class NothingIsKeptWhenThereIsAPlaceToPostTest(NoCommentCase):
    tracker = {"kind": "github", "repo": "you/app"}

    def test_a_posted_answer_is_not_also_kept_by_forge(self):
        self.store_refinement(dict(QUESTION))
        out, stopped = self.run_cmd(self.forge.cmd_refine, ["answer", "7", "1", ANSWER])
        self.assertIsNone(stopped, out)
        self.assertTrue(any("gh issue comment" in l for l in self.calls), self.calls)
        self.assertEqual(self.kept(), "")


class HiddenContentIsNotKeptTest(NoCommentCase):
    def test_an_answer_with_hidden_content_is_held_back_as_when_posting(self):
        self.store_refinement(dict(QUESTION))
        out, stopped = self.run_cmd(self.forge.cmd_refine, ["answer", "7", "1", "Firefox\u202e only"])
        self.assertIsNotNone(stopped, out)
        self.assertEqual(self.kept(), "")
        self.assertNotIn("_answered", self.forge.load_refine(self.c, "7")["questions"][0])
