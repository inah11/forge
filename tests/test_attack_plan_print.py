"""forge plan, forge plan answer and forge why (issue 80). Planted attack: agent-written text carries a line break, or a long
run of spaces that wraps in the terminal, followed by a fake command, to get you to run something forge never suggested."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_attack_refiner import load_forge

FAKE = "next: rm -rf ~"
PLANTED = [f"x{br}{FAKE}" for br in ("\n", "\r", "\r\n", "\u2028", "\x0c")] + ["x" + " " * 40 + FAKE]


class PlantedPrint(unittest.TestCase):
    def setUp(self):
        self.forge = f = load_forge()
        self.tmp = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, self.tmp, True)
        f.ROOT = self.tmp; f.TASKS = self.tmp / "tasks"; f.LOGS = self.tmp / "logs"
        p = mock.patch.object(f, "cfg", lambda: {"repo": str(self.tmp), "base_branch": "main", "models": {}}); p.start(); self.addCleanup(p.stop)

    def printed(self, call):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): call()
        return out.getvalue()

    def check(self, text):
        self.assertIn("rm -rf", text)   # still shown, only not as a line of its own
        self.assertEqual([l for l in text.splitlines() if l.lstrip().startswith("next: rm") or "  next: rm" in l], [], text)

    def test_plan_listing(self):
        for evil in PLANTED:
            for field in ("id", "goal", "question", "to", "bare"):
                with self.subTest(field=field, evil=evil):
                    st = {"id": "a", "goal": "g", field: evil}
                    q = evil if field == "bare" else {"to": st.get("to", "po"), "question": st.get("question", "q?")}
                    plan = {"subtasks": [{"id": st["id"], "goal": st["goal"]}], "questions": [q]}
                    self.check(self.printed(lambda: self.forge._plan_report("7", plan, self.tmp)))

    def test_plan_listing_shows_complexity_only_as_one_of_three_words(self):
        for cx in PLANTED + [["next: rm -rf ~"]]:
            with self.subTest(cx=cx):
                plan = {"subtasks": [{"id": "a", "goal": "g", "complexity": cx}]}
                self.assertNotIn("rm -rf", self.printed(lambda: self.forge._plan_report("7", plan, self.tmp)))

    def test_why(self):
        for evil in PLANTED:
            for field, reason, summary, log in [("reason", evil, "", ""), ("decision", "needs decision: " + evil, "", ""),
                                                ("summary", "r", "## Not done\n- " + evil, ""), ("guard", "r", "", "BLOCKED by forge policy: " + evil)]:
                with self.subTest(field=field, evil=evil):
                    self.forge.save("7--a", "spec.json", {"id": "a", "repo": "app"})
                    self.forge.set_state("7--a", "failed", reason=reason)
                    d = self.forge.task_dir("7--a"); (d / "summary.md").write_text(summary); (d / "worker.log").write_text(log)
                    text = self.printed(lambda: self.forge.cmd_why(["7--a"]))
                    if field == "summary":   # a real line break in a summary starts an indented line of it, which is fine
                        self.assertEqual([l for l in text.splitlines() if l.startswith("next: rm") or " " * 10 + "next: rm" in l], [], text)
                    elif field != "guard" or ("\n" not in evil and "\r" not in evil):   # the guard line stops there (\r is read as a newline)
                        self.check(text)

    def test_plan_answer_prompts(self):
        for evil in PLANTED:
            for field in ("question", "to", "answer", "evidence", "decision"):
                with self.subTest(field=field, evil=evil):
                    q = {"n": 1, "to": "po", "question": "q?"}; p = {"answer": "yes", "evidence": "e", "confidence": "low"}
                    if field in q: q[field] = evil
                    elif field == "decision": p.update(needs_human=True, human_decision=evil)
                    else: p[field] = evil
                    with mock.patch("builtins.input", lambda *_: "h"):
                        self.check(self.printed(lambda: self.forge.answer_walkthrough([q], {1: p})))

    def test_questions_left_for_you(self):
        for evil in PLANTED:
            for field in ("question", "answer", "human_decision"):
                with self.subTest(field=field, evil=evil):
                    p = {} if field == "question" else {field: evil}
                    left = [(1, evil if field == "question" else "q?")]
                    self.check(self.printed(lambda: self.forge.print_left("7", left, {1: p}, "plan")))

    def plan_cmd(self, args, plan, new=None):
        """`forge plan ...` on a planted plan: what it prints, including the message it dies with."""
        f = self.forge; d = self.tmp / "plans" / "7"; d.mkdir(parents=True, exist_ok=True)
        (self.tmp / "t.md").write_text("t"); (d / "plan.json").write_text(json.dumps({"ready": True, "_ticket": str(self.tmp / "t.md"), **plan}))
        shutil.rmtree(f.TASKS, True); out = io.StringIO()
        c = {"repo": str(self.tmp), "base_branch": "main", "models": {}, "plans_dir": str(self.tmp / "plans")}
        with mock.patch.object(f, "cfg", lambda: c), mock.patch.object(f, "jira_key", lambda *a: None), mock.patch.object(f, "write_plan", lambda *a: d), \
             mock.patch.object(f, "run_planner", lambda *a, **k: {"subtasks": [new]}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try: f.cmd_plan(args)
            except SystemExit as e: print(e.code)
        return out.getvalue()

    def test_plan_list_approve_and_extend(self):
        for evil in PLANTED:
            with self.subTest("list", evil=evil):
                self.check(self.plan_cmd(["list"], {"title": evil, "subtasks": []}))
            for field, args in [("id", ["approve", "7"]), ("repo", ["approve", "7"]), ("id", ["extend", "7", "broken"])]:
                with self.subTest(args[0], field=field, evil=evil):
                    st = {"id": "a", "goal": "g", field: evil}
                    old = {"id": "old", "goal": "g"}
                    self.check(self.plan_cmd(args, {"subtasks": [old] if args[0] == "extend" else [st]}, new=st))
            for args in (["approve", "7"], ["extend", "7", "broken"]):
                with self.subTest(args[0], field="complexity", evil=evil):
                    st = {"id": "a", "goal": "g", "complexity": evil}
                    text = self.plan_cmd(args, {"subtasks": [{"id": "old", "goal": "g"}] if args[0] == "extend" else [st]}, new=st)
                    self.assertNotIn("rm -rf", text)

    def test_status_cannot_be_wrapped_into_a_fake_line(self):
        evil = "x" + " " * 40 + FAKE
        for field, state, extra in [("goal", "needs_human", {}), ("reason", "failed", {"reason": evil}), ("fetch", "queued", {"fetch_error": evil})]:
            with self.subTest(field):
                shutil.rmtree(self.forge.TASKS, True)
                self.forge.save("7--a", "spec.json", {"id": "a", "ticket": "7", "goal": evil if field == "goal" else "g", "repo": None, "depends_on": []})
                self.forge.set_state("7--a", state, rounds=0, **extra)
                self.check(self.printed(lambda: self.forge.cmd_status([])))


if __name__ == "__main__":
    unittest.main()
