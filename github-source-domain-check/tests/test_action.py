"""Tests of the wiring in action.yml.

Checks that both steps get the same inputs through env (never through an
expression inside run), that the scan is skipped in a dry run, that nothing
can continue on error, and that every input the scripts rely on is declared.

The file is read as text, standard library only.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import re
import unittest
from pathlib import Path

COMPONENT = Path(__file__).resolve().parent.parent
TEXT = (COMPONENT / "action.yml").read_text(encoding="utf-8")
INPUTS = (
    "path",
    "allowlist-file",
    "baseline-file",
    "scan-paths",
    "exclude-paths",
    "allow-reserved",
    "allow-single-label",
    "allow-private-ip",
    "dry-run",
)
ENV_NAMES = (
    "CHECK_PATH",
    "ALLOWLIST_FILE",
    "BASELINE_FILE",
    "SCAN_PATHS",
    "EXCLUDE_PATHS",
    "ALLOW_RESERVED",
    "ALLOW_SINGLE_LABEL",
    "ALLOW_PRIVATE_IP",
)


def declared(section):
    block = re.search(rf"^{section}:\n((?:  .*\n|\n)+)", TEXT, re.M).group(1)
    return re.findall(r"^  ([a-z-]+):$", block, re.M)


def step(name):
    match = re.search(rf"^    - name: {re.escape(name)}\n((?:      .*\n|\n)+)", TEXT, re.M)
    return match.group(1)


class ActionWiringTest(unittest.TestCase):
    def test_inputs_are_declared(self):
        self.assertEqual(declared("inputs"), list(INPUTS))

    def test_the_allowlist_file_is_required_and_has_no_default(self):
        block = re.search(r"  allowlist-file:\n((?:    .*\n)+)", TEXT).group(1)
        self.assertIn("required: true", block)
        self.assertNotIn("default:", block)

    def test_no_expression_inside_run(self):
        for block in re.findall(r"^        (?:python3 .*\n(?:          .*\n)*)", TEXT, re.M):
            self.assertNotIn("${{", block)

    def test_both_steps_map_every_input_through_env(self):
        for name in ("Check the inputs", "Scan the files"):
            body = step(name)
            for env_name in ENV_NAMES:
                with self.subTest(step=name, env=env_name):
                    self.assertRegex(body, rf"{env_name}: \$\{{\{{ inputs\.[a-z-]+ \}}\}}")
        plan, scan = step("Check the inputs"), step("Scan the files")
        self.assertIn("DRY_RUN: ${{ inputs.dry-run }}", plan)
        self.assertNotIn("DRY_RUN", scan)

    def test_plan_runs_always_and_the_scan_never_in_a_dry_run(self):
        self.assertNotIn("if:", step("Check the inputs"))
        self.assertIn("if: ${{ inputs.dry-run != 'true' }}", step("Scan the files"))
        self.assertLess(TEXT.index("- name: Check the inputs"), TEXT.index("- name: Scan the files"))

    def test_the_scan_writes_the_job_summary_and_has_an_id(self):
        body = step("Scan the files")
        self.assertIn("id: scan", body)
        self.assertIn('--summary-file="$GITHUB_STEP_SUMMARY"', body)

    def test_scripts_run_isolated_from_the_action_path(self):
        self.assertEqual(TEXT.count('python3 -I "$GITHUB_ACTION_PATH/scripts/check.py"'), 2)

    def test_never_continues_on_error(self):
        self.assertNotIn("continue-on-error", TEXT)
        self.assertNotIn("|| true", TEXT)

    def test_the_action_names_no_domain_of_its_own(self):
        for line in TEXT.splitlines():
            self.assertNotRegex(line, r"[A-Za-z0-9-]+\.(com|net|org|br|io|dev)\b")


if __name__ == "__main__":
    unittest.main()
