"""Tests of the wiring in action.yml.

Checks that the plan step and the scan step get the same inputs through env
(never through an expression inside run), that the scan is skipped in a dry
run, that nothing can continue on error, and that every input and output the
scripts rely on is declared.

The file is read as text, standard library only.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import re
import unittest
from pathlib import Path

COMPONENT = Path(__file__).resolve().parent.parent
TEXT = (COMPONENT / "action.yml").read_text(encoding="utf-8")
INPUTS = ("path", "forbidden-packages", "forbidden-binaries", "forbidden-namespaces", "source-directories", "dry-run")
ENV_NAMES = ("CHECK_PATH", "FORBIDDEN_PACKAGES", "FORBIDDEN_BINARIES", "FORBIDDEN_NAMESPACES", "SOURCE_DIRECTORIES")


def declared(section):
    block = re.search(rf"^{section}:\n((?:  .*\n|\n)+)", TEXT, re.M).group(1)
    return re.findall(r"^  ([a-z-]+):$", block, re.M)


def step(name):
    match = re.search(rf"^    - name: {re.escape(name)}\n((?:      .*\n|\n)+)", TEXT, re.M)
    return match.group(1)


class ActionWiringTest(unittest.TestCase):
    def test_inputs_and_outputs_are_declared(self):
        self.assertEqual(declared("inputs"), list(INPUTS))
        self.assertEqual(declared("outputs"), ["violations", "scanned-files"])

    def test_outputs_come_from_the_scan_step(self):
        for output in ("violations", "scanned-files"):
            with self.subTest(output=output):
                self.assertIn(f"value: ${{{{ steps.scan.outputs.{output} }}}}", TEXT)

    def test_no_expression_inside_run(self):
        for block in re.findall(r"^        (?:python3 .*\n(?:          .*\n)*)", TEXT, re.M):
            self.assertNotIn("${{", block)

    def test_both_steps_map_every_input_through_env(self):
        for name in ("Check the inputs", "Scan for proprietary dependencies"):
            body = step(name)
            for env_name in ENV_NAMES:
                with self.subTest(step=name, env=env_name):
                    self.assertRegex(body, rf"{env_name}: \$\{{\{{ inputs\.[a-z-]+ \}}\}}")
        plan, scan = step("Check the inputs"), step("Scan for proprietary dependencies")
        self.assertIn("DRY_RUN: ${{ inputs.dry-run }}", plan)
        self.assertNotIn("DRY_RUN", scan)

    def test_plan_runs_always_and_scan_never_in_a_dry_run(self):
        self.assertNotIn("if:", step("Check the inputs"))
        self.assertIn("if: ${{ inputs.dry-run != 'true' }}", step("Scan for proprietary dependencies"))
        self.assertLess(TEXT.index("- name: Check the inputs"), TEXT.index("- name: Scan for proprietary dependencies"))

    def test_scan_writes_outputs_and_summary_and_has_an_id(self):
        body = step("Scan for proprietary dependencies")
        self.assertIn("id: scan", body)
        self.assertIn('--github-output="$GITHUB_OUTPUT"', body)
        self.assertIn('--summary-file="$GITHUB_STEP_SUMMARY"', body)

    def test_scripts_run_isolated_from_the_action_path(self):
        self.assertEqual(TEXT.count('python3 -I "$GITHUB_ACTION_PATH/scripts/check.py"'), 2)

    def test_never_continues_on_error(self):
        self.assertNotIn("continue-on-error", TEXT)
        self.assertNotIn("|| true", TEXT)

    def test_default_denylists_are_empty(self):
        for name in ("forbidden-packages", "forbidden-binaries", "forbidden-namespaces"):
            with self.subTest(input=name):
                self.assertRegex(TEXT, rf'  {name}:\n(?:    .*\n)*?    default: ""')


if __name__ == "__main__":
    unittest.main()
