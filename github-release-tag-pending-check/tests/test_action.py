"""Tests of the wiring in action.yml (read as text, standard library only).

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import re
import unittest
from pathlib import Path

COMPONENT = Path(__file__).resolve().parent.parent
TEXT = (COMPONENT / "action.yml").read_text(encoding="utf-8")
INPUTS = ["path", "manifest-file", "config-file", "base-ref", "head-ref", "head-sha", "changed-files", "dry-run"]
OUTPUTS = ["result", "pending-tags", "workflow-files"]


def declared(section):
    block = re.search(rf"^{section}:\n((?:  .*\n|\n)+)", TEXT, re.M).group(1)
    return re.findall(r"^  ([a-z-]+):$", block, re.M)


class ActionWiringTest(unittest.TestCase):
    def test_inputs_and_outputs_are_declared(self):
        self.assertEqual(declared("inputs"), INPUTS)
        self.assertEqual(declared("outputs"), OUTPUTS)

    def test_outputs_come_from_the_check_step(self):
        for output in OUTPUTS:
            with self.subTest(output=output):
                self.assertIn(f"value: ${{{{ steps.check.outputs.{output} }}}}", TEXT)

    def test_every_input_reaches_the_script_through_env(self):
        for name in INPUTS:
            with self.subTest(input=name):
                self.assertRegex(TEXT, rf"\$\{{\{{ inputs\.{name} \}}\}}")
        run = TEXT[TEXT.index("      run: |"):]
        self.assertNotIn("${{", run)

    def test_script_runs_isolated_from_the_action_path(self):
        self.assertEqual(TEXT.count('python3 -I "$GITHUB_ACTION_PATH/scripts/check.py"'), 1)

    def test_never_continues_on_error_and_has_no_secret(self):
        self.assertNotIn("continue-on-error", TEXT)
        self.assertNotIn("|| true", TEXT)
        self.assertNotIn("secrets.", TEXT)


if __name__ == "__main__":
    unittest.main()
