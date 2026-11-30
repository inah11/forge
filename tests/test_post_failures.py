"""A comment the tracker did not accept must not be recorded as posted, answered or passed to the planner."""
import contextlib
import io
import subprocess
from unittest import mock

from test_attack_refiner import TrackerPostCase


class CommentCase(TrackerPostCase):
    comment_fails = True

    def setUp(self):
        super().setUp()
        (self.tmp / "tickets").mkdir()
        (self.tmp / "tickets" / "7.md").write_text("# 7\n\nThe export button is broken.\n")
        self.c["repos"] = {"app": str(self.tmp / "app")}

    def fake_sh(self, cmd, cwd=None, check=True, capture=True, env=None):
        if self.comment_fails and "gh issue comment" in str(cmd):
            self.calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 401: Bad credentials")
        return super().fake_sh(cmd, cwd, check, capture, env)

    def comments_sent(self):
        return [l for l in self.calls if "comment" in l]

    def save(self):
        self.forge.save_refine(self.c, "7", {"verdict": "NOT_READY", "summary": "s", "proposed_edits": [],
                                             "questions": [{"n": 1, "to": "reporter", "question": "Which browser?", "why": "w"}]})

    def question(self):
        return self.forge.load_refine(self.c, "7")["questions"][0]

    def run_forge(self, fn, answers=()):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch("builtins.input", side_effect=list(answers)):
            result = fn()
        return out.getvalue(), result

    def plan_answer(self):
        ticket = self.tmp / "7.md"
        ticket.write_text("# 7\n")
        plan = {"questions": [{"n": 1, "to": "tech-lead", "question": "Which DB?"}], "_ticket": str(ticket), "_repo": "app"}
        props = {1: {"n": 1, "answer": "Postgres", "evidence": "e", "confidence": "high", "needs_human": False}}
        self.planner = mock.Mock(return_value={})
        with mock.patch.object(self.forge, "read_plan", return_value=plan), \
                mock.patch.object(self.forge, "techlead_answers", return_value=props), \
                mock.patch.object(self.forge, "run_planner", self.planner), \
                mock.patch.object(self.forge, "write_plan", mock.Mock()), \
                mock.patch.object(self.forge, "_plan_report", mock.Mock()):
            return self.run_forge(lambda: self.forge.plan_answer(self.c, "7", auto=True))

    def refine_answer(self):
        self.save()
        props = {1: {"n": 1, "answer": "Safari", "evidence": "e", "confidence": "high", "needs_human": False}}
        with mock.patch.object(self.forge, "techlead_answers", return_value=props):
            return self.run_forge(lambda: self.forge.refine_answer(self.c, "7", auto=True))


class FailedCommentTest(CommentCase):
    def test_failed_post_leaves_questions_unposted_and_can_be_retried(self):
        self.save()
        out, _ = self.run_forge(lambda: self.forge.cmd_refine(["post", "7"]), ["y"])
        self.assertIn("FAILED", out)
        self.assertFalse(self.question().get("_posted"))
        self.comment_fails = False
        self.run_forge(lambda: self.forge.cmd_refine(["post", "7"]), ["y"])
        self.assertTrue(self.question().get("_posted"))
        self.assertEqual(len(self.comments_sent()), 2)

    def test_failed_post_leaves_refine_question_open(self):
        out, done = self.refine_answer()
        self.assertFalse(done)
        self.assertNotIn("posted 1 answer", out)
        self.assertIn("left for you (1)", out)
        self.assertFalse(self.question().get("_answered"))

    def test_failed_post_keeps_the_answer_from_the_planner(self):
        out, done = self.plan_answer()
        self.assertFalse(done)
        self.assertIn("left for you (1)", out)
        self.planner.assert_not_called()

    def test_failed_direct_answer_exits_non_zero_and_records_nothing(self):
        self.save()
        with self.assertRaises(SystemExit) as stop:
            self.run_forge(lambda: self.forge.cmd_refine(["answer", "7", "1", "Safari"]))
        self.assertNotEqual(stop.exception.code, 0)
        self.assertFalse(self.question().get("_answered"))


class NoCommentCommandTest(CommentCase):
    """tracker kind "none": nothing can be posted. Questions stay unposted; answers still count, being used locally."""

    def setUp(self):
        super().setUp()
        self.c["tracker"] = {"kind": "none"}

    def test_questions_are_shown_to_paste_and_stay_unposted(self):
        self.save()
        out, _ = self.run_forge(lambda: self.forge.cmd_refine(["post", "7"]), [])   # nothing to confirm
        self.assertIn("Which browser?", out)
        self.assertIn("no comment command", out)
        self.assertFalse(self.question().get("_posted"))

    def test_answers_still_reach_the_planner_and_say_nothing_was_posted(self):
        out, done = self.plan_answer()
        self.assertTrue(done)
        self.planner.assert_called_once()
        self.assertIn("no comment command", out)
        self.assertNotIn("posted 1 answer", out)
