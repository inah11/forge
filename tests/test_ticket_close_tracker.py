"""A tracker that refused the close must not leave the ticket marked closed (issue 24).

`forge ticket close KEY` wrote tickets/KEY.closed and printed "closed KEY" whatever the tracker answered, so `forge status`, `next:` and
the TUI showed a ticket as closed while it was open. Now the marker is written only after the tracker accepted the close, a retry does not
post the closing comment twice or lose the audit PR link, and the other comments forge posts (plan approved, approve link, ready for
review) say what is missing on the tracker when it refuses them.

A real local git origin (as in test_attack_audit); `gh` and the tracker commands are faked.
"""
import contextlib
import io
import json
import subprocess
from unittest import mock

import test_attack_approve as approve_tests
import test_attack_audit as audit_tests
import test_attack_links as link_tests
import test_plan_decisions as plan_tests
import test_publish_committed as publish_tests

JIRA = {"kind": "jira", "comment": "jc {key} {text}", "transition": "jt {key} {state}", "states": {"done": "Done"}}


class CloseCase(audit_tests.PublishCase):
    def setUp(self):
        super().setUp()
        self.c["audit"] = False   # the audit path has its own test below
        self.issue_close_rc = 0
        self.comment_rc = 0
        self.transition_rc = 0
        self.jira = []   # (kind, command) of every Jira-style tracker command sent

    def fake_sh(self, cmd, cwd=None, check=True, capture=True, env=None):
        line = cmd if isinstance(cmd, str) else " ".join(cmd)
        if isinstance(cmd, str) and "gh issue close" in cmd:
            self.gh.append(cmd)
            return subprocess.CompletedProcess(cmd, self.issue_close_rc, stdout="", stderr="HTTP 502: Bad gateway" if self.issue_close_rc else "")
        if line.startswith("jc ") or line.startswith("jt "):
            self.jira.append(line)
            rc = self.comment_rc if line.startswith("jc ") else self.transition_rc
            return subprocess.CompletedProcess(cmd, rc, stdout="", stderr="HTTP 401: Bad credentials" if rc else "")
        return super().fake_sh(cmd, cwd=cwd, check=check, capture=capture, env=env)

    def use_jira(self):
        self.c["tracker"] = dict(JIRA)

    def marker(self, name): return self.tmp / "tickets" / name

    def closed(self): return self.marker("7.closed").exists()

    def progress(self): return json.loads(self.marker("7.closing.json").read_text()) if self.marker("7.closing.json").exists() else {}

    def sent(self, prefix): return [l for l in self.jira if l.startswith(prefix)]


class GitHubCloseRefusedTest(CloseCase):
    def test_a_refused_close_is_not_marked_closed_and_names_the_retry(self):
        self.issue_close_rc = 1
        out, stopped = self.close("y")
        self.assertTrue(stopped, out)
        self.assertFalse(self.closed())
        self.assertNotIn("closed 7", out.splitlines())
        self.assertIn("Bad gateway", out)
        self.assertIn("forge ticket close 7", out)

    def test_the_retry_closes_it(self):
        self.issue_close_rc = 1
        self.close("y")
        self.issue_close_rc = 0
        out, stopped = self.close("y")
        self.assertFalse(stopped, out)
        self.assertTrue(self.closed()); self.assertIn("closed 7", out.splitlines())

    def test_an_accepted_close_still_marks_it(self):
        out, stopped = self.close("y")
        self.assertFalse(stopped, out)
        self.assertTrue(self.closed())
        self.assertFalse(self.marker("7.closing.json").exists())


class JiraCloseTest(CloseCase):
    def setUp(self):
        super().setUp(); self.use_jira()

    def test_a_refused_comment_stops_before_any_state_change_and_marks_nothing(self):
        self.comment_rc = 1
        out, stopped = self.close("y")
        self.assertTrue(stopped, out)
        self.assertFalse(self.closed())
        self.assertEqual(self.sent("jt "), [])
        self.assertNotIn("comment_posted", self.progress())
        self.assertIn("forge ticket close 7", out)

    def test_a_refused_state_change_keeps_the_comment_recorded_and_marks_nothing(self):
        self.transition_rc = 1
        out, stopped = self.close("y", "n")   # the second answer: is it already Done by hand?
        self.assertTrue(stopped, out)
        self.assertFalse(self.closed())
        self.assertIn("comment_posted", self.progress())
        self.assertIn("is not posted again", out)
        self.assertIn("forge ticket close 7", out)

    def test_the_retry_posts_the_comment_once_and_retries_the_state_change(self):
        self.transition_rc = 1
        self.close("y", "n")
        self.transition_rc = 0
        out, stopped = self.close("y")
        self.assertFalse(stopped, out)
        self.assertEqual(len(self.sent("jc ")), 1, self.jira)
        self.assertEqual(len(self.sent("jt ")), 2, self.jira)
        self.assertTrue(self.closed())
        self.assertFalse(self.marker("7.closing.json").exists())

    def test_a_ticket_moved_to_done_by_hand_can_be_marked_closed_when_the_move_keeps_failing(self):
        self.transition_rc = 1   # the workflow refuses Done from the state the ticket is in
        out, stopped = self.close("y", "y")
        self.assertFalse(stopped, out)
        self.assertIn("FAILED", out); self.assertEqual(len(self.sent("jt ")), 1)   # tried once, then trusted you
        self.assertTrue(self.closed())
        self.assertFalse(self.marker("7.closing.json").exists())
        self.assertEqual(len(self.sent("jc ")), 1)

    def test_no_answer_to_that_question_marks_nothing(self):
        self.transition_rc = 1
        out, stopped = self.close("y", EOFError())
        self.assertTrue(stopped, out)
        self.assertFalse(self.closed()); self.assertIn("comment_posted", self.progress())

    def test_a_good_close_posts_one_comment_and_moves_the_ticket(self):
        out, stopped = self.close("y")
        self.assertFalse(stopped, out)
        self.assertEqual((len(self.sent("jc ")), len(self.sent("jt "))), (1, 1))
        self.assertTrue(self.closed())

    def test_a_tracker_with_no_comment_or_done_state_still_closes(self):
        self.c["tracker"] = {"kind": "none"}
        out, stopped = self.close("y")
        self.assertFalse(stopped, out)
        self.assertEqual(self.jira, [])
        self.assertTrue(self.closed())


class AuditPrSurvivesTheRetryTest(CloseCase):
    def test_the_retried_closing_comment_still_lists_the_audit_pr(self):
        self.c["audit"] = True
        self.issue_close_rc = 1
        out, stopped = self.close("y")   # the audit is published, then the tracker refuses the close
        self.assertTrue(stopped, out)
        self.assertFalse(self.closed())
        self.git("fetch", "-q", "origin"); self.git("merge", "-q", "--ff-only", "origin/forge/7-audit"); self.git("push", "-q", "origin", "main")   # the audit PR got merged
        self.gh.clear(); self.issue_close_rc = 0
        out, stopped = self.close("y")   # the audit is on base now: skipped
        self.assertFalse(stopped, out)
        self.assertIn("audit already committed", out)
        closing = [l for l in self.gh if "gh issue close" in l]
        self.assertEqual(len(closing), 1)
        self.assertIn("pull/99", closing[0])


class OtherCommentsSayWhenTheTrackerRefusesTest(plan_tests.DecisionsCase):
    def refuse(self, comment=True, transition=True):
        real = self.fake_sh
        def fake(cmd, cwd=None, check=True, capture=True, env=None):
            line = cmd if isinstance(cmd, str) else " ".join(cmd)
            if (comment and "gh issue comment" in line) or (transition and line.startswith("tt ")):
                self.calls.append(line); return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 401: Bad credentials")
            return real(cmd, cwd, check, capture, env)
        p = mock.patch.object(self.forge, "sh", fake); p.start(); self.addCleanup(p.stop)

    def test_plan_approve_says_the_comment_and_the_state_change_are_not_on_the_ticket(self):
        self.c["tracker"] = {"kind": "github", "repo": "you/app", "transition": "tt {key} {state}", "states": {"in_progress": "doing"}}
        self.refuse()
        self.store()
        out, stopped = self.approve()
        self.assertIsNone(stopped, out)   # the plan is approved all the same
        self.assertEqual(self.spec()["id"], "a")
        self.assertIn("NOT on 7", out); self.assertIn("Plan approved. Subtasks: a", out)
        self.assertRegex(out, r"NOT moved.*doing|doing.*NOT moved")

    def test_an_accepted_comment_says_nothing_extra(self):
        self.c["tracker"] = {"kind": "github", "repo": "you/app"}
        self.store()
        out, stopped = self.approve()
        self.assertIsNone(stopped, out)
        self.assertNotIn("NOT", out)

    def test_the_text_shown_is_redacted_and_a_tracker_with_no_comment_command_is_not_blamed(self):
        secret = audit_tests.PLANTED_KEY
        self.refuse()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertIs(self.forge.post_or_say(self.c, "7", "see " + secret, "the note"), False)
        self.assertIn("the note is NOT on 7", out.getvalue())
        self.assertNotIn(audit_tests.KEY_BODY, out.getvalue())
        self.c["tracker"] = {"kind": "none"}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertIsNone(self.forge.post_or_say(self.c, "7", "x", "the note"))
        self.assertNotIn("NOT", out.getvalue())


class ApproveCommentsSayWhenTheTrackerRefusesTest(publish_tests.PublishCase):
    def test_the_pr_link_comment_of_a_later_publish(self):
        self.committed()
        with mock.patch.object(self.forge, "jira_comment", lambda c, k, t: False):
            out, stopped = self.approve("--pr")
        self.assertIsNone(stopped, out)
        self.assertIn("NOT on 7", out); self.assertIn(publish_tests.PR, out)


class FirstApproveCommentsTest(approve_tests.ApproveCase):
    def test_the_link_and_the_ready_for_review_step_say_when_the_tracker_refuses(self):
        f = self.forge
        f.save(self.tid, "spec.json", {**f.load(self.tid, "spec.json"), "jira": "7"})
        self.round()
        out = io.StringIO()
        with mock.patch.object(f, "jira_comment", lambda c, k, t: False), mock.patch.object(f, "jira_transition", lambda c, k, s: False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            f.cmd_approve([self.tid, "-m", "m"])
        self.assertIn("the PR link comment is NOT on 7", out.getvalue())
        self.assertIn("the 'ready for review' comment is NOT on 7", out.getvalue())
        self.assertRegex(out.getvalue(), r"NOT moved.*in_review|in_review.*NOT moved")
        self.assertEqual(self.state()["state"], "approved")


class OwnerRunCommentTest(link_tests.LinkCase):
    def test_a_refused_owner_run_pass_comment_is_said(self):
        f = self.forge; tid = "7--api"
        f.save(tid, "spec.json", {"id": tid, "jira": "7", "owner_run": {"steps": [{"run": "true"}], "evidence": [], "checks": []}})
        f.save(tid, "state.json", {"state": "owner"})
        out = io.StringIO()
        with mock.patch.object(f, "check_identity", mock.Mock()), mock.patch.object(f, "jira_comment", lambda c, k, t: False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), contextlib.suppress(SystemExit):
            f.cmd_owner(["run", tid])
        self.assertEqual(f.load(tid, "state.json")["state"], "approved", out.getvalue())
        self.assertIn("the owner-run PASS comment is NOT on 7", out.getvalue())


if __name__ == "__main__":
    import unittest
    unittest.main()
