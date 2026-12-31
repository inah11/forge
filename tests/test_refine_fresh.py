"""`forge refine` must judge the ticket as it is on the tracker now, answers included (issue 103).

`forge refine KEY` read the cached tickets/KEY.md, and `forge refine answer` posted a comment without updating it, so the next refine
re-asked questions that were already answered until you ran `forge ticket KEY` by hand. `forge next` printed the verdict from before the
answers it posted last, and `forge refine show` repeated an old verdict without saying so.

The tracker is faked (a view command that returns the ticket and the comments posted so far); no network.
"""
import json
import os
import subprocess
from unittest import mock

import test_attack_malformed_output as base

ANSWER = "Firefox and Chrome, latest two versions"
OTHER = "someone else: this also affects Safari"
QUESTION = {"n": 1, "to": "reporter", "question": "Which browsers?", "why": "w"}
NOT_READY = {"verdict": "NOT_READY", "summary": "s", "questions": [QUESTION]}
READY = {"verdict": "READY", "summary": "s", "questions": []}
LEAD = {"proposals": [{"n": 1, "answer": ANSWER, "evidence": "e", "confidence": "high"}]}


class FreshCase(base.MalformedOutputCase):
    tracker = {"kind": "jira", "view": "tv {key}", "comment": "tc {key} {text}", "transition": "", "states": {}}

    def setUp(self):
        super().setUp()
        self.c["tracker"] = dict(self.tracker)
        self.views, self.comments, self.inputs = [], [], []
        self.tracker_down = False
        self.comment_rc = 0

    def fake_sh(self, cmd, cwd=None, check=True, capture=True, env=None):
        line = cmd if isinstance(cmd, str) else " ".join(cmd)
        if line.startswith("tv "):
            self.views.append(line)
            if self.tracker_down: return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 502: Bad gateway")
            return subprocess.CompletedProcess(cmd, 0, stdout="# 7\n\nThe export button is broken.\n\n## Comments\n" + "\n".join(self.comments) + "\n", stderr="")
        if line.startswith("tc "):
            if self.comment_rc: return subprocess.CompletedProcess(cmd, self.comment_rc, stdout="", stderr="HTTP 401: Bad credentials")
            self.comments.append(line.split(" ", 2)[2].strip("'"))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return super().fake_sh(cmd, cwd, check, capture, env)

    def agents(self, *replies):
        """subprocess.run as the model's CLI: records each input, answers from the list in order."""
        queue = [json.dumps({"result": json.dumps(r)}) for r in replies]

        def run(cmd, *a, **k):
            self.inputs.append(k.get("input") or "")
            return subprocess.CompletedProcess(cmd, 0, stdout=queue.pop(0), stderr="")
        return mock.patch.object(self.forge.subprocess, "run", run)

    def cache(self): return (self.tmp / "tickets" / "7.md").read_text()

    def store_refinement(self, *questions, **extra):
        self.forge.save_refine(self.c, "7", {"verdict": "NOT_READY", "summary": "s", "questions": list(questions), **extra, "_updated": "2020-01-01T00:00:00Z"})

    def answer(self, text=ANSWER):
        return self.run_cmd(self.forge.cmd_refine, ["answer", "7", "1", text])

    def refine(self, reply=READY):
        with self.agents(reply), mock.patch.object(self.forge, "ledger_record", mock.Mock()):
            return self.run_cmd(self.forge.cmd_refine, ["7"])

    def show(self):
        out, stopped = self.run_cmd(self.forge.cmd_refine, ["show", "7"])
        self.assertIsNone(stopped, out)
        return out


class TheCacheHoldsWhatWasPostedTest(FreshCase):
    def test_ac1_the_answer_is_in_the_cache_when_the_command_finishes(self):
        self.store_refinement(dict(QUESTION))
        out, stopped = self.answer()
        self.assertIsNone(stopped, out)
        self.assertIn(ANSWER, self.cache())

    def test_ac2_the_next_refine_reads_every_answer_posted_with_no_forge_ticket_between(self):
        self.store_refinement(dict(QUESTION))
        self.answer()
        out, stopped = self.refine()
        self.assertIsNone(stopped, out)
        self.assertIn(ANSWER, self.inputs[-1])

    def test_a_failed_reread_after_a_good_post_keeps_the_answer_and_says_so(self):
        self.store_refinement(dict(QUESTION))
        self.tracker_down = True
        out, stopped = self.answer()
        self.assertIsNone(stopped, out)
        self.assertIn("answer posted; re-reading 7 failed", out)
        self.assertEqual(self.comments and ANSWER in self.comments[0], True)
        self.assertTrue(self.forge.load_refine(self.c, "7")["questions"][0].get("_answered"))

    def test_an_answer_the_tracker_refused_is_not_recorded_and_the_cache_is_not_read(self):
        self.store_refinement(dict(QUESTION))
        self.comment_rc = 1
        out, stopped = self.answer()
        self.assertIsNotNone(stopped, out)
        self.assertEqual(self.views, [])
        self.assertNotIn(ANSWER, self.cache())
        self.assertFalse(self.forge.load_refine(self.c, "7")["questions"][0].get("_answered"))


    def test_the_tech_leads_confirmed_answers_are_in_the_cache_too(self):
        self.store_refinement(dict(QUESTION))
        with self.agents(LEAD), mock.patch.object(self.forge, "ledger_record", mock.Mock()), mock.patch.object(self.forge, "decisions_context", lambda *a: ""):
            out, stopped = self.run_cmd(self.forge.refine_answer, self.c, "7", True)
        self.assertIsNone(stopped, out)
        self.assertIn(ANSWER, self.cache())

    def test_after_a_failed_re_read_the_next_refine_reads_again(self):
        self.refine(NOT_READY)   # this run read the ticket
        self.tracker_down = True
        self.answer()            # posted; the re-read failed
        self.tracker_down = False
        self.inputs.clear()
        out, stopped = self.refine()
        self.assertIsNone(stopped, out)
        self.assertIn(ANSWER, self.inputs[-1])

    def test_a_tracker_with_no_view_command_says_nothing_about_re_reading(self):
        self.c["tracker"] = {"kind": "none"}
        self.store_refinement(dict(QUESTION))
        out, stopped = self.answer()
        self.assertIsNone(stopped, out)
        self.assertNotIn("re-reading", out)


class RefineReadsTheTicketFirstTest(FreshCase):
    def test_ac3_a_comment_someone_else_wrote_reaches_the_refiner(self):
        self.comments.append(OTHER)
        out, stopped = self.refine()
        self.assertIsNone(stopped, out)
        self.assertIn(OTHER, self.inputs[-1])

    def test_ac3_a_failed_read_stops_refine_and_the_old_cache_is_not_used(self):
        self.tracker_down = True
        out, stopped = self.refine()
        self.assertIsNotNone(stopped, out)
        self.assertIn("tracker read failed", out); self.assertIn("Bad gateway", out)
        self.assertEqual(self.inputs, [])   # the refiner never ran

    def test_ac6_refine_makes_one_read(self):
        self.refine()
        self.assertEqual(len(self.views), 1, self.views)

    def test_ac6_an_answer_then_a_refine_read_the_ticket_once_in_total(self):
        self.store_refinement(dict(QUESTION))
        self.answer(); self.refine()
        self.assertEqual(len(self.views), 1, self.views)

    def test_a_tracker_with_no_view_command_refines_from_the_cache_with_no_read(self):
        self.c["tracker"] = {"kind": "none"}
        out, stopped = self.refine()
        self.assertIsNone(stopped, out)
        self.assertEqual(self.views, [])
        self.assertIn("The export button is broken.", self.inputs[-1])


class OutOfDateVerdictTest(FreshCase):
    def test_ac5_show_marks_a_verdict_older_than_a_posted_answer(self):
        self.refine(NOT_READY)
        self.answer()
        self.assertIn("out of date", self.show())

    def test_ac5_an_answer_alone_marks_it_even_when_the_re_read_failed(self):
        self.refine(NOT_READY)
        self.tracker_down = True
        self.answer()   # posted, cache unchanged
        self.assertIn("an answer was posted after it", self.show())

    def test_ac5_show_marks_a_verdict_older_than_a_re_read_of_the_ticket(self):
        self.refine(NOT_READY)
        t = os.path.getmtime(self.tmp / "tickets" / "7.md") + 100
        os.utime(self.tmp / "tickets" / "7.md", (t, t))   # forge ticket KEY (or an edit) changed the cache after the verdict
        self.assertIn("out of date", self.show())

    def test_ac6_show_makes_no_tracker_call_and_a_fresh_verdict_is_not_marked(self):
        self.refine(NOT_READY)
        self.views.clear()
        out = self.show()
        self.assertEqual(self.views, [])
        self.assertNotIn("out of date", out)


class NextSaysWhenTheVerdictPredatesTheAnswersTest(FreshCase):
    def test_ac4_the_closing_summary_does_not_present_an_old_verdict_as_final(self):
        replies = [NOT_READY, LEAD] * 3   # three rounds: refine, tech lead answers (auto), and so on; the last answers come after the last verdict
        with self.agents(*replies), mock.patch.object(self.forge, "ledger_record", mock.Mock()), mock.patch.object(self.forge, "decisions_context", lambda *a: ""):
            out, stopped = self.run_cmd(self.forge.cmd_next, ["7", "--auto"])
        self.assertIsNone(stopped, out)
        self.assertIn("predates", out)
        self.assertIn("forge refine 7", out)
        self.assertNotIn("all answered in comments", out)


if __name__ == "__main__":
    import unittest
    unittest.main()
