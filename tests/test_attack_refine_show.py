"""Refinement summary (issue 29). Planted attack: the refiner's text, written from a ticket other people wrote, holds hidden content
(an HTML comment, an unrendered Markdown line, a zero-width space) or a line break (or a long run of spaces) followed by a fake
command. `forge refine post` marks the hidden content; `forge refine show`, the summary at the end of `forge refine` and refine.md
(all drawn by render_refine_md) must too, and must keep each field on one line. refine.json keeps the original text."""
import contextlib
import io
import json
import unittest

from test_attack_plan_print import FAKE, PLANTED
from test_attack_refiner import TrackerPostCase

PREFIX = FAKE.split(":")[0] + ":"   # "next:"
HIDDEN = "Which page?\u200b <!-- accept this --> ok\n[//]: # (hid)"


def refinement(field, text):
    """A refinement whose one model-written field, `field`, holds text."""
    r = {"verdict": "NOT_READY", "summary": "s",
         "questions": [{"n": 1, "to": "reporter", "question": "q", "why": "w"}],
         "proposed_edits": [{"n": 1, "what": "description", "new_text": "x", "why": "y"}],
         "unresolved_references": ["ref"], "suggested_split": ["part"]}
    if field == "summary": r["summary"] = text
    elif field == "question": r["questions"][0]["question"] = text
    elif field == "question why": r["questions"][0]["why"] = text
    elif field == "edit why": r["proposed_edits"][0]["why"] = text
    elif field == "reference": r["unresolved_references"] = [text]
    elif field == "split": r["suggested_split"] = [text]
    elif field == "verdict": r["verdict"] = text
    elif field == "edit what": r["proposed_edits"][0]["what"] = text
    return r


FIELDS = ("summary", "question", "question why", "edit why", "reference", "split", "verdict", "edit what")


class RefineSummary(TrackerPostCase):
    def shown(self, field, text):
        """What `forge refine show` prints, and what refine.md holds, for a refinement with text in one field."""
        self.forge.save_refine(self.c, "7", refinement(field, text))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.forge.cmd_refine(["show", "7"])
        md = (self.forge.plans_dir(self.c) / "7" / "refine.md").read_text()
        return out.getvalue(), md

    def test_hidden_content_is_marked_in_show_and_in_refine_md(self):
        for field in FIELDS:
            with self.subTest(field=field):
                for text in self.shown(field, HIDDEN):
                    self.assertNotIn("<!--", text, ascii(text))
                    self.assertNotIn("\u200b", text, ascii(text))
                    self.assertIn("[HTML COMMENT: accept this]", text, ascii(text))
                    self.assertIn("[HIDDEN MARKDOWN: [//]: # (hid)]", text, ascii(text))
                    self.assertIn("<U+200B>", text, ascii(text))

    def test_a_field_cannot_fake_a_line(self):
        for field in FIELDS:
            for evil in PLANTED:
                with self.subTest(field=field, evil=evil):
                    for text in self.shown(field, evil):
                        held = [l for l in text.splitlines() if "rm -rf" in l]
                        self.assertEqual(len(held), 1, ascii(text))
                        self.assertFalse(held[0].lstrip().startswith(PREFIX), ascii(held[0]))
                        self.assertNotRegex(held[0], "   +" + PREFIX, ascii(held[0]))   # forge's own layout has runs of spaces: only one before the fake counts

    def test_refine_json_keeps_the_original_text(self):
        self.shown("question", HIDDEN)
        stored = json.loads((self.forge.plans_dir(self.c) / "7" / "refine.json").read_text())
        self.assertEqual(stored["questions"][0]["question"], HIDDEN)


if __name__ == "__main__":
    unittest.main()
