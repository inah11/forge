"""forge tui (issue 74), planted attacks and behaviour the design doc's grids do not show.
Attack: agent-written text (goal, reason, summary, findings, review), a task id, a PR link and a repo name carry terminal control codes,
newlines, invisible and zero-width characters. None of it may move the cursor, fake a row, or reach the next: line."""
import contextlib
import copy
import io
import json
import os
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from test_attack_refiner import load_forge
from test_tui import sample, task

EVIL = "x\x1b[2J\x1b]0;pwned\x07\r\nnext: run rm -rf ~\u202e\u200b\u2028\x9b31m\tend"
SIZES = [(80, 24), (80, 60), (119, 40), (120, 24), (120, 32), (200, 70)]


class TuiCase(unittest.TestCase):
    def setUp(self):
        self.forge = load_forge(); self.tui = self.forge.load_tui()
        self.snap = sample(); self.view = self.tui.new_view(self.snap, sel="3--bad-input")

    def draw(self, w=120, h=32): return self.tui.render(self.snap, self.view, w, h)
    def key(self, *keys):
        for k in keys: out = self.tui.handle(k, self.snap, self.view); self.draw()
        return out


class PlantedText(TuiCase):
    def setUp(self):
        super().setUp()
        self.snap["tasks"].append(task("9--evil", "failed", goal=EVIL, reason=EVIL, summary=EVIL * 40, review=EVIL, findings=[EVIL] * 9, repo=EVIL, pr=EVIL, failure="env: see reason"))
        self.snap["tasks"].append(task("9--a\x1b[2J; rm -rf ~", "needs_human", goal="g", after=[]))

    def frames(self):
        for w, h in SIZES:
            for t in self.snap["tasks"]:
                for screen, focus in (("dashboard", 0), ("detail", 0), ("detail", 1), ("detail", 2)):
                    self.view = self.tui.new_view(self.snap, sel=t["id"], screen=screen, focus=focus)
                    yield w, h, self.draw(w, h)

    def test_no_control_or_invisible_character_reaches_a_cell(self):
        for w, h, s in self.frames():
            for row in s.cells:
                for text, _ in row: self.assertFalse([c for c in text if c in "\t\n" or self.forge.hidden_char(c)], (w, h, text))

    def test_every_frame_is_exactly_the_terminal_size_with_known_pairs(self):
        for w, h, s in self.frames():
            self.assertEqual((len(s.cells), {len(r) for r in s.cells}), (h, {w}))
            self.assertLessEqual(set("".join(s.pairs())), set(self.tui.PAIRS))

    def test_planted_text_is_shown_marked(self):
        self.view = self.tui.new_view(self.snap, sel="9--evil")
        s = self.draw(); y = next(i for i, r in enumerate(s.text()) if r.startswith("│ goal"))
        self.assertIn('"x<U+001B>[2J<U+001B>]0;pwned<U+0007> next', s.text()[y])
        self.assertEqual(s.pairs()[y].count("E"), 24)

    def test_planted_text_never_starts_a_row_or_enters_next(self):
        for w, h, s in self.frames():
            box = [r for r in s.text()[-4:-1]]
            self.assertEqual(sum("next: " in r for r in box), 1)
            self.assertNotIn("rm -rf", "".join(box)); self.assertNotIn("pwned", "".join(box))

    def test_a_hostile_id_is_quoted_and_never_put_in_a_command(self):
        self.snap["tasks"] = [self.snap["tasks"][-1]]
        for state in ("needs_human", "failed", "owner"):
            self.snap["tasks"][0].update(state=state, owner_run=True, failure="env: see reason"); step = self.tui.next_step(self.snap)
            self.assertNotIn("rm", step["cmd"] + step["context"] + step["then"])
        self.view = self.tui.new_view(self.snap); self.assertIn('"9--a<U+001B>[2J; r…"', self.draw().text()[4])

    def test_forge_owned_surfaces_hold_no_agent_text_for_any_state(self):
        for state in self.tui.STATES:
            self.snap["tasks"] = [task("9--evil", state, goal=EVIL, reason=EVIL, pr=EVIL, repo=EVIL, failure="env: see reason", after=[("9--x" + EVIL, "not merged")])]
            self.view = self.tui.new_view(self.snap); s = self.draw()
            for text, pairs in zip(s.text(), s.pairs()):
                self.assertNotIn("pwned", "".join(c for c, p in zip(text, pairs) if p in "WK"), state)

    def test_stacked_accents_stay_in_their_cell(self):
        a = self.tui.atoms("e" + "\u0301" * 50 + "z")
        self.assertEqual(self.tui.width(a), 2); self.assertLessEqual(len(a[0][0]), 3)

    def test_wide_characters_keep_the_borders_in_place(self):
        self.snap["tasks"][3]["goal"] = self.snap["tasks"][3]["summary"] = "笔记 export 🎉 " * 30
        for screen in ("dashboard", "detail"):
            self.view = self.tui.new_view(self.snap, sel="2--export-json", screen=screen)
            for row in self.draw().text()[1:-1]:
                cells = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in row)
                self.assertEqual(cells, 120); self.assertIn(row[-1], "║│╗╝┐┘")

    def test_a_cut_never_splits_a_token(self):
        for w in range(3, 60):
            text = "".join(x[0] for x in self.tui.quoted("ab\x1bcd\x1b" * 9, w))
            self.assertLessEqual(len(text), w); self.assertNotRegex(text.replace("<U+001B>", ""), r"[<>U+]"); self.assertTrue(text.endswith('…"'))


class Commands(TuiCase):
    def test_a_command_is_never_cut(self):
        long = "7--" + "a" * 57
        for state, run in (("failed", False), ("owner", True), ("owner", False)):
            self.snap["tasks"] = [task(long, state, owner_run=run, failure="env: see reason")]; self.view = self.tui.new_view(self.snap)
            cmd = self.tui.next_step(self.snap)["cmd"]; self.assertIn(long, cmd)
            for w, h in SIZES: self.assertIn(cmd, self.draw(w, h).text()[-3], (state, w))

    def test_next_agrees_with_forge_status(self):
        """Same first move as bin/forge next_step for each state on its own."""
        for state, want in (("needs_human", "forge review --open"), ("failed", "forge why 5--t"), ("owner", "forge owner run 5--t")):
            self.snap["tasks"] = [task("5--t", state, owner_run=True)]; self.assertEqual(self.tui.next_step(self.snap)["cmd"], want)

    def test_a_checkout_waiting_for_a_pull_is_not_called_unapproved_work(self):
        self.snap.update(loop=True, tasks=[task("5--t", "queued", after=[("5--a", "not pulled")])])
        step = self.tui.next_step(self.snap)
        self.assertEqual(step["cmd"], "forge status"); self.assertIn("pull", step["context"]); self.assertNotIn("not approved", step["context"])
        self.assertIn("not pulled", "\n".join(self.draw().text()))   # and the row says it too

    def test_stopped_loop_with_ready_work_says_start_it(self):
        self.snap.update(loop=False, tasks=[task("5--t", "queued")]); self.assertEqual(self.tui.next_step(self.snap)["cmd"], "forge loop")
        self.assertIn("A", self.draw().pairs()[0])


class Keys(TuiCase):
    def sel(self): return self.view["sel"][1]

    def test_arrows_and_jk_step_over_tasks_and_folded_tickets(self):
        self.key("home"); self.assertEqual(self.view["sel"], ("ticket", "1"))
        self.key("down"); self.assertEqual(self.sel(), "2--export-json")
        self.key("j", "j", "j"); self.assertEqual(self.sel(), "3--bad-input")
        self.key("down"); self.assertEqual(self.sel(), "3--bad-input")
        self.key("k"); self.assertEqual(self.sel(), "2--search-docs")
        self.key("up", "end"); self.assertEqual(self.sel(), "3--bad-input")
        self.key("pgup"); self.assertEqual(self.view["sel"], ("ticket", "1")); self.key("pgdn"); self.assertEqual(self.sel(), "3--bad-input")

    def test_fold_and_unfold(self):
        self.key("left"); self.assertEqual(self.view["sel"], ("ticket", "3")); self.assertNotIn("  3--bad-input", "\n".join(self.draw().text()[:14]))
        self.key("right"); self.key("down"); self.assertEqual(self.sel(), "3--bad-input")
        self.key("home", "enter"); self.assertIn("1--tags-command", "\n".join(self.draw().text())); self.key("enter"); self.assertNotIn("1--tags-command", "\n".join(self.draw().text()))

    def test_n_selects_the_task_named_in_next_even_when_folded_or_filtered(self):
        self.view["folded"]["2"] = True; self.view["filter"] = "active"; self.key("n"); self.assertEqual(self.sel(), "2--export-json"); self.assertIn("S", self.draw().pairs()[5])

    def test_filter_cycles_and_shows_in_the_border(self):
        self.key("f"); s = self.draw().text(); self.assertIn("filter: yours", s[1]); self.assertNotIn("2--search-docs", "\n".join(s[:14]))
        self.key("f"); s = self.draw(80, 24).text(); self.assertIn("filter: active", s[1]); self.assertIn("2--search-by-text", "\n".join(s[:12]))
        self.key("f"); self.assertIn("filter: all", self.draw().text()[1])

    def test_help_opens_closes_and_swallows_other_keys(self):
        for opened, closed in (("f1", "f1"), ("?", "esc")):
            self.key(opened); self.assertTrue(self.view["help"]); self.key("up"); self.assertEqual(self.sel(), "3--bad-input"); self.key(closed); self.assertFalse(self.view["help"])
        self.key("?"); self.assertEqual(self.key("q"), "quit")

    def test_quit_refresh_redraw(self):
        self.assertEqual([self.key(k) for k in ("q", "alt-x", "ctrl-l", "r")], ["quit", "quit", "redraw", "refresh"])

    def test_detail_panes_scrolling_and_tasks(self):
        self.key("n", "enter"); self.assertEqual(self.view["screen"], "detail")
        self.key("down"); self.assertIn("lines 2-17 of 18", "\n".join(self.draw().text()))
        self.key("end"); self.assertIn("lines 3-18 of 18", "\n".join(self.draw().text())); self.key("up"); self.assertIn("lines 2-17", "\n".join(self.draw().text()))
        self.key("home", "pgdn"); self.assertIn("lines 3-18", "\n".join(self.draw().text()))
        self.key("tab"); self.assertIn("╔", self.draw().text()[1]); self.key("tab", "shift-tab", "shift-tab"); self.assertEqual(self.view["focus"], 0)
        self.key("]"); self.assertEqual(self.sel(), "2--search-by-text"); self.key("[", "["); self.assertEqual(self.sel(), "1--tags-command")
        self.key("esc"); self.assertEqual((self.view["screen"], self.sel()), ("dashboard", "1--tags-command")); self.assertIn("S", "".join(self.draw().pairs()[3:14]))

    def test_mouse(self):
        y = next(i for i, r in enumerate(self.draw().text()) if "2--search-docs" in r)
        self.tui.mouse("click", 9, y, self.snap, self.view); self.assertEqual(self.sel(), "2--search-docs")
        self.tui.mouse("double", 9, y - 2, self.snap, self.view); self.assertEqual((self.view["screen"], self.sel()), ("detail", "2--export-json"))
        self.draw(); self.tui.mouse("wheel-down", 5, 15, self.snap, self.view); self.draw(); self.assertEqual(self.view["scroll"][0], 2)

    def test_a_long_list_scrolls_and_keeps_the_selection_visible(self):
        self.snap["tasks"] = [task(f"4--t{i}", "queued") for i in range(50)]; self.view = self.tui.new_view(self.snap)
        for key in ("end", "home", "pgdn", "pgdn", "up"):
            self.key(key); s = self.draw(80, 24); self.assertTrue(any("SSS" in r for r in s.pairs()[3:11]), key)
        self.tui.mouse("wheel-down", 5, 5, self.snap, self.view); top = self.view["top"]; self.draw(80, 24); self.assertEqual(self.view["top"], top)

    def test_selection_survives_a_refresh_and_a_vanished_task(self):
        self.snap["tasks"] = self.snap["tasks"][:-1]; self.tui.settle(self.snap, self.view); self.assertEqual(self.sel(), "2--export-json")


class Sizes(TuiCase):
    def test_too_small_says_so(self):
        for w, h in ((79, 24), (80, 23), (20, 3), (1, 1)):
            s = self.draw(w, h); self.assertEqual([len(r) for r in s.text()], [w] * h)
            if w > 40: self.assertEqual("".join(s.text()).strip(), f"forge needs 80×24 (now {w}×{h})")

    def test_help_shows_every_key_at_80x24(self):
        self.key("?"); text = "\n".join(self.draw(80, 24).text())
        for key in ("Up/Dn  k/j", "PgUp/PgDn", "Home/End", "Enter", "Left/Right", "F1  ?", "Esc", "q  Alt+X", "Ctrl+L", "Tab", "Shift+Tab", "[  ]", "Click", "Dbl-click", "Wheel"): self.assertIn(key, text)
        self.assertIn("another terminal.", text)


class DataCase(unittest.TestCase):
    """A forge folder of its own, with task files to read."""
    def setUp(self):
        self.forge = f = load_forge(); self.tmp = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        f.ROOT = self.tmp; f.TASKS = self.tmp / "tasks"; f.LEDGER = self.tmp / "ledger.jsonl"; (self.tmp / "logs").mkdir(); (self.tmp / "tickets").mkdir()
        self.c = {"plans_dir": str(self.tmp / "plans")}

    def add(self, tid, state, spec=None, history=(), **extra):
        self.forge.save(tid, "spec.json", {"id": tid.split("--")[1], "ticket": tid.split("--")[0], "goal": "g", "depends_on": [], "complexity": "medium", **(spec or {})})
        self.forge.save(tid, "state.json", {"state": state, "history": [{"t": f"2026-12-18T15:5{i}:00Z", "state": s} for i, s in enumerate(history)], **extra})

    def loop(self, alive):
        (self.tmp / "logs" / "loop.version").write_text(f"81 {os.getpid() if alive else 999999999} now")

    def draw(self, w=120, h=32, **view):
        tui = self.forge.load_tui(); snap = self.forge.dashboard_data(self.c, view.get("sel")); return snap, tui.render(snap, tui.new_view(snap, **view), w, h)


class RealData(DataCase):
    """dashboard_data reads forge's own task files."""
    def test_agent_reason_stays_out_of_notes_and_next(self):
        self.add("5--a", "failed", reason="blocked: " + EVIL); self.add("5--b", "failed", reason=EVIL)
        snap, s = self.draw(); self.assertEqual([t["failure"] for t in snap["tasks"]], ["worker: blocked, see reason", "env: see reason"])
        self.assertIn("worker: blocked, see reason", s.text()[4]); self.assertNotIn("pwned", s.text()[-3] + s.text()[4] + s.text()[5])

    def test_history_is_deduplicated_and_counts_rework(self):
        self.add("5--a", "needs_human", history=["queued", "running", "running", "reviewing", "queued", "running", "reviewing", "needs_human"], rounds=1)
        snap, s = self.draw(); self.assertEqual([x[1] for x in snap["tasks"][0]["history"]], ["queued", "running", "reviewing", "queued", "running", "reviewing", "needs_human"])
        self.assertEqual("\n".join(s.text()).count("rework r1"), 1)

    def test_dependency_review_summary_and_closed(self):
        self.add("5--a", "approved", pr_url="https://github.com/you/app/pull/9"); self.add("5--b", "queued", spec={"depends_on": ["a"]}); self.add("4--z", "approved", merged=True)
        (self.tmp / "tickets" / "4.closed").write_text(""); (self.forge.task_dir("5--a") / "summary.md").write_text("did it")
        self.forge.save("5--a", "review.json", {"verdict": "APPROVE", "risk": "low", "summary_for_human": "fine", "findings": [{"issue": "a nit", "severity": "minor", "file": "a.py", "line": 3}]})
        snap, s = self.draw(sel="5--a"); text = "\n".join(s.text())
        self.assertIn("next: gh pr view --web https://github.com/you/app/pull/9   (merge this PR; 1 queued task waits)", s.text()[-3])
        for want in ("✓ ticket 4  1 subtask merged; issue closed", "after a (PR not merged)", "https://github.com/you/app/pull/9", '"did it"', "approve, risk low, 1 finding"): self.assertIn(want, text)

    def test_unknown_review_values_are_not_shown_as_forges_words(self):
        self.add("5--a", "needs_human"); self.forge.save("5--a", "review.json", {"verdict": EVIL, "risk": EVIL, "findings": None})
        snap, s = self.draw(); self.assertEqual((snap["tasks"][0]["verdict"], snap["tasks"][0]["risk"], snap["tasks"][0]["findings"]), ("", "-", []))

    def test_no_tasks_and_no_terminal(self):
        self.loop(alive=False)
        snap, s = self.draw(); self.assertIn("next: forge loop   (the loop is stopped and there are no tasks)", s.text()[-3])
        with mock.patch("sys.stdin", io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit): self.forge.cmd_tui([])
        self.assertIn("needs a terminal", err.getvalue() + out.getvalue())


class ReviewFindings(DataCase):
    """The review of PR #75, one test per finding."""
    def tui_and(self, tasks, **snap):
        tui = self.forge.load_tui(); return tui, {**sample(), "tasks": tasks, **snap}

    def test_1_a_long_summary_does_not_freeze_the_screen(self):
        tui, snap = self.tui_and([task("5--a", "needs_human", summary="word " * 6000, goal="y " * 6000)])
        for screen in ("dashboard", "detail"):
            t0 = time.time(); tui.render(snap, tui.new_view(snap, screen=screen, sel="5--a"), 120, 32); self.assertLess(time.time() - t0, 2, screen)

    def test_2_a_failing_fetch_is_shown(self):
        self.add("5--a", "queued", fetch_error="could not fetch origin\x1b[2J boom"); self.loop(alive=True)
        snap, s = self.draw(); text = "\n".join(s.text())
        self.assertIn("retrying: fetch failed, see reason", s.text()[4]); self.assertIn("forge status", s.text()[-3]); self.assertIn("could not fetch origin<U+001B>", text)
        self.assertNotIn("boom", s.text()[4] + s.text()[-3])

    def test_3_a_failed_task_gets_only_forge_why(self):
        self.add("5--a", "failed", reason="needs decision: which format?")
        snap, s = self.draw(); self.assertIn("next: forge why 5--a", s.text()[-3]); self.assertNotIn("reject", s.text()[-3])

    def test_4_a_review_of_the_wrong_shape_does_not_close_the_dashboard(self):
        self.add("5--a", "needs_human")
        for review in ({"findings": 3}, {"verdict": ["APPROVE"]}, {"findings": "text"}, ["not", "an", "object"], {"risk": {}, "summary_for_human": 7}):
            self.forge.save("5--a", "review.json", review)
            snap, s = self.draw(); self.assertEqual((snap["tasks"][0]["verdict"], snap["tasks"][0]["findings"]), ("", []), review)

    def test_5_no_alarm_when_forge_loop_was_never_used(self):
        self.add("5--a", "queued")
        snap, s = self.draw(); self.assertNotIn("stopped", s.text()[0]); self.assertNotIn("A", s.pairs()[0]); self.assertNotIn("next: forge loop", s.text()[-3])
        self.loop(alive=False); snap, s = self.draw(); self.assertIn("loop stopped", s.text()[0]); self.assertIn("next: forge loop", s.text()[-3])

    def test_6_the_update_steps_copy_the_dashboard(self):
        steps = (Path(__file__).resolve().parent.parent / "CHEATSHEET.md").read_text().split("## Installing a drop")[1].split("\n## ")[0]
        self.assertIn("forge/tui.py", steps)

    def test_7_n_works_when_the_filter_shows_nothing(self):
        tui, snap = self.tui_and([task("5--a", "needs_human")]); view = tui.new_view(snap, filter="active")
        tui.handle("n", snap, view); self.assertEqual((view["sel"], view["filter"]), (("task", "5--a"), "all"))

    def test_8_no_ticket_close_for_tasks_without_a_ticket(self):
        tui, snap = self.tui_and([task("adhoc--fix-1200", "approved")])
        self.assertNotIn("ticket close", tui.next_step(snap)["cmd"])


if __name__ == "__main__":
    unittest.main()
