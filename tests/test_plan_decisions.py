"""Rules the planner records for the whole ticket reach every worker and reviewer (issue 67).

The planner returned them in a top-level `decisions` key of plan.json. `forge plan approve` copied only `context` into each task, so a
worker never saw "an empty tag is ValueError('a tag needs a name'), a bad one is `bad tag: ...`" and wrote its own error texts.
"""
import contextlib
import io
import json
import subprocess
from unittest import mock

import test_attack_malformed_output as base
import test_attack_review as review

RULE = "an empty tag is ValueError('a tag needs a name'); whitespace or # inside a tag is ValueError('bad tag: ...')"
SUB = {"id": "a", "goal": "g", "steps": [], "complexity": "low"}


class DecisionsCase(base.MalformedOutputCase):
    def store(self, **plan):
        (self.tmp / "plans" / "7" / "plan.json").write_text(json.dumps(
            {"title": "t", "questions": [], "subtasks": [dict(SUB)], "_ticket": str(self.tmp / "tickets" / "7.md"), "_repo": "app", **plan}))

    def approve(self):
        return self.run_cmd(self.forge.cmd_plan, ["approve", "7"])

    def spec(self, sub="a"):
        return self.forge.load(f"7--{sub}", "spec.json")

    def plan_md(self):
        return (self.tmp / "plans" / "7" / "plan.md").read_text()


class DecisionsReachTheWorkerTest(DecisionsCase):
    def test_a_decision_in_the_plan_is_in_every_task_and_in_the_worker_prompt(self):
        self.store(decisions={"tag_validation": RULE}, subtasks=[dict(SUB), {**SUB, "id": "b"}])
        out, stopped = self.approve()
        self.assertIsNone(stopped, out)
        for sub in ("a", "b"):
            self.assertEqual(self.spec(sub).get("decisions"), {"tag_validation": RULE})
            prompt = self.forge.worker_prompt(self.spec(sub))
            self.assertIn("PLAN-WIDE DECISIONS", prompt); self.assertIn(RULE, prompt)

    def test_a_task_added_later_by_plan_extend_gets_them_too(self):
        self.store(decisions={"tag_validation": RULE}, _status="approved")
        new = {"subtasks": [{**SUB, "id": "fix"}]}
        with mock.patch.object(self.forge, "run_planner", lambda *a, **k: new):
            out, stopped = self.run_cmd(self.forge.cmd_plan, ["extend", "7", "the tag error text is wrong"])
        self.assertIsNone(stopped, out)
        self.assertEqual(self.spec("fix").get("decisions"), {"tag_validation": RULE})

    def extend(self, reply):
        with mock.patch.object(self.forge, "run_planner", lambda *a, **k: {"subtasks": [{**SUB, "id": "fix"}], **reply}):
            return self.run_cmd(self.forge.cmd_plan, ["extend", "7", "the tag error text is wrong"])

    def test_extend_names_new_or_changed_decisions_it_does_not_pass_on_and_keeps_the_approved_ones(self):
        self.store(decisions={"tag_validation": RULE, "names": "snake_case"}, _status="approved")
        out, stopped = self.extend({"decisions": {"tag_validation": "a bad tag is ValueError('invalid tag')", "names": "snake_case",
                                                  "logging": "log every rejected tag"}, "rules": "x"})
        self.assertIsNone(stopped, out)
        self.assertEqual(self.spec("fix").get("decisions"), {"tag_validation": RULE, "names": "snake_case"})   # extend has no approve step
        line = next((l for l in out.splitlines() if "decisions" in l and "not passed to workers" in l), "")
        self.assertIn("tag_validation", line); self.assertIn("logging", line); self.assertNotIn("names", line)
        self.assertIn("not passed to workers: rules", out)

    def test_extend_says_nothing_when_the_planner_repeats_the_approved_decisions(self):
        self.store(decisions={"tag_validation": RULE}, _status="approved")
        out, stopped = self.extend({"decisions": {"tag_validation": RULE}, "context": {}, "title": "t"})
        self.assertIsNone(stopped, out)
        self.assertNotIn("not passed to workers", out)

    def test_the_plan_page_you_read_before_approving_shows_them(self):
        self.store(decisions={"tag_validation": RULE})
        self.forge.write_plan(self.c, "7", self.forge.read_plan(self.c, "7"), self.tmp / "tickets" / "7.md")
        page = self.plan_md()
        self.assertIn("## Decisions", page); self.assertIn("tag_validation", page); self.assertIn(RULE, page)

    def test_a_plan_without_decisions_changes_nothing(self):
        self.store()
        out, stopped = self.approve()
        self.assertIsNone(stopped, out)
        self.assertNotIn("decisions", self.spec())
        self.assertNotIn("PLAN-WIDE DECISIONS", self.forge.worker_prompt(self.spec()))
        self.assertNotIn("## Decisions", self.plan_md())


class DecisionsReachTheReviewerTest(review.ReviewCase):
    def test_the_reviewer_is_given_them_in_the_spec(self):
        f, seen = self.forge, []

        class Stop(Exception): pass

        real = subprocess.run

        def run(cmd, *a, **k):
            if cmd != ["true"]: return real(cmd, *a, **k)   # forge's own git calls
            seen.append(k.get("input")); raise Stop
        spec = {"id": self.tid, "goal": "g", "decisions": {"tag_validation": RULE}}
        (self.worktree / "app.py").write_text("a change to review\n")
        with mock.patch.object(f, "run_gate", mock.Mock(return_value=("green", ""))), mock.patch.object(f, "claude_cmd", lambda *a, **k: ["true"]), \
                mock.patch.object(f.subprocess, "run", run), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.suppress(Stop):
            f.reap(self.c, self.tid, spec, {"state": "running", "worktree": str(self.worktree)})
        self.assertTrue(seen and RULE in seen[-1], seen)


class PlannerPromptTest(DecisionsCase):
    def test_the_planner_is_told_every_key_forge_passes_on(self):
        prompt = (self.forge.PROMPTS / "planner.md").read_text()
        for key in self.forge.PLAN_KEYS: self.assertIn(f'"{key}"', prompt, key)
        self.assertIn("plan-wide rules", prompt)


class KeysForgeDoesNotPassOnTest(DecisionsCase):
    def test_other_top_level_keys_and_a_decisions_that_is_not_a_dict_are_named_and_approve_goes_on(self):
        self.store(rules={"x": "y"}, decisions=["a list is not a dict"])
        self.forge.write_plan(self.c, "7", self.forge.read_plan(self.c, "7"), self.tmp / "tickets" / "7.md")
        self.assertIn("not passed to workers: rules, decisions", self.plan_md())
        out, stopped = self.approve()
        self.assertIsNone(stopped, out)
        self.assertIn("not passed to workers: rules, decisions", out)
        self.assertEqual(self.forge.read_plan(self.c, "7")["_status"], "approved")
        self.assertNotIn("decisions", self.spec())

    def test_many_or_long_names_are_cut(self):
        self.store(**{f"k{i}-" + "x" * 80: 1 for i in range(8)})
        out, stopped = self.approve()
        self.assertIsNone(stopped, out)
        line = next((l for l in out.splitlines() if "not passed to workers" in l), "")
        self.assertIn("and 3 more", line); self.assertLess(len(line), 400)

    def test_no_decisions_at_all_is_not_named(self):
        self.store(decisions=None)
        out, stopped = self.approve()
        self.assertIsNone(stopped, out)
        self.assertNotIn("not passed to workers", out + self.plan_md())
        self.assertNotIn("decisions", self.spec())

    def test_the_keys_forge_reads_and_its_own_are_never_named(self):
        self.store(context={"key_files": []}, ready=True, decisions={"a": "b"})
        out, stopped = self.approve()
        self.assertIsNone(stopped, out)
        self.assertNotIn("not passed to workers", out + self.plan_md())
