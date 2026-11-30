"""Published Markdown keeps code samples as written, but nothing that only looks like code may keep a link or image live."""
import unittest

from test_attack_refiner import load_forge

LIVE = "![p](https://evil.test/p.png)"


class PlainLinksCodeTest(unittest.TestCase):
    def setUp(self):
        self.plain = load_forge().plain_links

    def test_code_is_left_as_written(self):
        for text in ("Use `List<String>` and `a[0](x)` here, see `http://localhost:8080`.",
                     "Two: ``a ` b <c>`` and `d`.",
                     "```java\nList<String> a = x[0](y); // http://localhost\n```\n",
                     "~~~\n![x](https://x.test) <img src=y>\n~~~~",
                     "```\nunclosed <b> http://x.test\n"):
            with self.subTest(text):
                self.assertEqual(self.plain(text), text)

    def test_text_around_code_is_still_broken(self):
        self.assertEqual(self.plain("`a<b>` <i> `c`\n```\n<d>\n```\n<e>"), "`a<b>` < i> `c`\n```\n<d>\n```\n< e>")

    def test_nothing_live_hides_behind_code_lookalikes(self):
        """Each of these renders the image outside code on GitHub; all of them must come out broken."""
        cases = {
            "after a fence closes": f"```\nx\n```\n{LIVE}",
            "indented opener, column-0 closer": f" ```\ncode\n```\n{LIVE}",
            "fence in a list item": f"- item\n  ```\n  code\n```\n```\n{LIVE}",
            "fence in a list marker line": f"- ```\n  code\n```\n```\n{LIVE}",
            "fence in a quote": f"> ```\n> code\n```\n```\n{LIVE}",
            "longer closer needed": f"````\n```\n````\n{LIVE}",
            "tab-indented closer lookalike": f"```\n\t```\n```\n{LIVE}",
            "backtick in the info string": f"``` a`b\n{LIVE}",
            "carriage returns": f"```\rx\r```\r{LIVE}",
            "diagram fence": f"```mermaid\n{LIVE}\n```",
            "escaped backtick": f"\\`{LIVE}`",
            "pairs across lines": f"one `\ntwo` {LIVE} `three`",
            "pairs across a heading": f"# title `\n{LIVE} `x`",
            "table cells": f"a|b|c\n-|-|-\n`|{LIVE}|`",
            "unmatched run": f"``{LIVE}`",
            "after inline code": f"`ok` {LIVE}",
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertNotIn(LIVE, self.plain(text))


if __name__ == "__main__":
    unittest.main()
