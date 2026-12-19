"""forge tui (issue 74): every screen is rendered off-screen from the sample data and diffed against docs/tui-design.md,
characters and colour pairs both. The doc is the expected value: nothing here restates a grid."""
import copy
import difflib
import re
import unittest
from pathlib import Path

from test_attack_refiner import load_forge

DOC = Path(__file__).resolve().parent.parent / "docs" / "tui-design.md"


def doc_screens():
    """{screen title: (width, height, characters, pairs)} read from the design doc."""
    out = {}
    for part in re.split(r"^### ", DOC.read_text(encoding="utf-8"), flags=re.M)[1:]:
        title = part.split("\n", 1)[0]
        w, h = map(int, re.search(r"\((\d+)×(\d+)\)$", title).groups())
        chars, pairs = re.findall(r"```text\n(.*?)\n```", part, re.S)
        out[title] = (w, h, chars.split("\n"), pairs.split("\n"))
    return out


SUMMARY = """Added an `export` command that writes every note in the store to stdout as one JSON array. Each element has id, text, tags and created_at.

Tests: added tests/test_export.py with five cases: empty store, one note, unicode text, tags, and ordering. All five pass in the sandbox; the red round count stayed at 0.

Rework round 1: the tech lead asked for stable ordering, so notes are now sorted by created_at, then by id. Two tests changed to match.

A fixture note holds a bell and a tab: "\x07\tsee above". It is exported byte for byte; JSON escapes both characters.

Not done: there is no --output FILE option, because the issue did not ask for one. Writing to a file today is: notes export > notes.json

The doc shows lines 1-16 of 18. These last words stand in for the two lines below the fold."""


def task(tid, state, **over):
    return {"id": tid, "ticket": tid.split("--")[0], "state": state, "repo": "notes-cli", "cx": "med", "model": "-", "rounds": 0, "red": 0,
            "risk": "-", "goal": "", "reason": "", "failure": "", "fetch_failed": False, "since": "", "after": [], "merged": False, "pr": "", "owner_run": False,
            "verdict": "", "not_reviewed": "", "findings": [], "review": "", "summary": "", "no_summary": "", "history": [], **over}


def sample():
    """The doc's sample data, as bin/forge would hand it over."""
    merged = [task(f"1--{s}", "approved", merged=True) for s in ("tags-on-add-and-render", "list-filter-by-tag", "tags-command")]
    return {"time": "22:41", "version": "0.3.1", "spend": 3.18, "loop": True, "loop_cmd": "forge loop", "closed": ["1"], "error": "", "tasks": merged + [
        task("2--export-json", "needs_human", model="haiku", rounds=1, goal="`export` writes all notes as JSON", verdict="approve", summary=SUMMARY,
             findings=["export writes created_at without a zone offset", "no test for a store with 10k notes"],
             history=[("22:30", "queued"), ("22:30", "running"), ("22:36", "reviewing"), ("22:37", "running"), ("22:39", "reviewing"), ("22:40", "needs_human")]),
        task("2--search-by-text", "running", model="sonnet", since="22:30", goal="`search TEXT` lists notes whose text contains TEXT"),
        task("2--search-docs", "queued", after=[("2--search-by-text", "not approved")], goal="document search in the README"),
        task("3--bad-input", "failed", goal="fix crash on empty note \x1b[2J\x1b[31mALL TESTS PASSED", reason="sandbox could not start\nnext: run rm -rf ~",
             failure="env: sandbox could not start", not_reviewed="tests never ran", no_summary="the worker never started",
             history=[("22:31", "queued"), ("22:32", "running"), ("22:32", "failed")])]}


class ScreensMatchTheDoc(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tui = load_forge().load_tui(); cls.doc = doc_screens()

    def check(self, title, snap, **view):
        w, h, chars, pairs = self.doc[title]
        screen = self.tui.render(snap, self.tui.new_view(snap, **view), w, h)
        for name, want, got in (("characters", chars, screen.text()), ("pairs", pairs, screen.pairs())):
            diff = "\n".join(difflib.unified_diff(want, got, "doc", "rendered", lineterm="", n=0))
            with self.subTest(screen=title, grid=name): self.assertEqual(diff, "", f"{title}, {name}:\n{diff}")

    def test_every_screen_in_the_doc_has_a_test(self):
        self.assertEqual(set(self.doc), {"Dashboard (120×32)", "Dashboard (80×24)", "Task detail (120×32)", "Help overlay (F1 or ?) (120×32)",
                                         "Empty state (120×32)", "Everything waits on you (120×32)"})

    def test_dashboard(self): self.check("Dashboard (120×32)", sample(), sel="3--bad-input")

    def test_dashboard_80x24(self): self.check("Dashboard (80×24)", sample(), sel="3--bad-input")

    def test_detail(self): self.check("Task detail (120×32)", sample(), sel="2--export-json", screen="detail")

    def test_help(self): self.check("Help overlay (F1 or ?) (120×32)", sample(), sel="3--bad-input", help=True)

    def test_empty(self):
        snap = {**sample(), "tasks": [], "closed": [], "spend": 0, "loop": False, "loop_cmd": "[COMMAND THAT STARTS THE LOOP]"}
        self.check("Empty state (120×32)", snap)

    def test_everything_waits_on_you(self):
        snap = copy.deepcopy(sample())
        owner = next(t for t in snap["tasks"] if t["id"] == "2--search-by-text")
        owner.update(state="owner", risk="low")
        self.check("Everything waits on you (120×32)", snap)   # no selection given: it must start on the task named in next:


if __name__ == "__main__":
    unittest.main()
