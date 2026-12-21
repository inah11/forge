import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "check.yml"

# A live (not commented-out) command that runs the whole tests/ suite.
RUNS_SUITE = re.compile(r"^\s*(?:run:\s*)?python3? -m unittest discover\b.*\s-s\s+tests\b", re.M)


class CiWorkflowTest(unittest.TestCase):
    def test_check_workflow_runs_the_unit_tests(self):
        self.assertRegex(
            WORKFLOW.read_text(),
            RUNS_SUITE,
            f"{WORKFLOW.name} must run `python3 -m unittest discover -s tests`",
        )

    def test_check_workflow_also_runs_the_terminal_text_tests_on_a_newer_python(self):
        """Python 3.13+ colours tracebacks, and only there can the traceback test fail."""
        text = WORKFLOW.read_text()
        self.assertRegex(text, r'python-version: "3\.1[3-9]"')
        self.assertRegex(text, r"python3? -m unittest discover\b.*\s-p\s+'?test_attack_terminal_text\.py")


if __name__ == "__main__":
    unittest.main()
