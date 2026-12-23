"""Tests of the wiring in action.yml.

Checks that PHP, Composer and the install come only from php-composer-setup
and the audit only from php-composer-scan, both as dry runs in a dry run,
that each step passes only inputs that its action declares, that
composer-auth reaches only the setup step, that the tool cache is opt-in
and keyed after the install, from the plan and the installed dependencies,
and the order of the steps.

The file is read with a small reader for its layout (two-space indentation),
standard library only.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENT = os.path.dirname(HERE)
ACTION = os.path.join(COMPONENT, "action.yml")
SETUP_ACTION = os.path.join(os.path.dirname(COMPONENT), "php-composer-setup", "action.yml")
SETUP_STEP = "Set up PHP and install the Composer dependencies"
AUDIT_STEP = "Audit the Composer dependencies"
RUN_STEP = "Run the library checks"
CACHE_STEP = "Restore the caches of the static check tools"
CACHE_KEY_STEP = "Build the tool cache key from the installed dependencies"
PLAN_STEP = "Check the inputs and plan the checks"
BC_PLAN_STEP = "Plan the backward-compatibility check"
BC_STEP = "Check the backward compatibility of the @api symbols"
QUALITY_PLAN_STEP = "Plan the mutation testing and the taint analysis"
MUTATION_STEP = "Run the mutation testing on the changed lines"
MUTATION_UPLOAD_STEP = "Upload the surviving mutants"
TAINT_STEP = "Run the taint analysis"
TAINT_UPLOAD_STEP = "Upload the taint analysis report"
COVERAGE_PLAN_STEP = "Plan the line coverage check"
COVERAGE_STEP = "Measure the line coverage"
COVERAGE_INPUTS = ("coverage", "coverage-floor")
MUTATION_INPUTS = ("mutation", "mutation-min-covered-msi", "mutation-paths", "mutation-git-diff-base")
SCAN_ACTION = os.path.join(os.path.dirname(COMPONENT), "php-composer-scan", "action.yml")
STEP_RE = re.compile(r"^    - name: (.+)$")
KEY_RE = re.compile(r"^      ([a-z-]+):\s*(.*)$")
INPUT_RE = re.compile(r"^  ([a-z-]+):$")


def upload_paths(step_name):
    """The path lines of the with: of a step, a single value or a "|" block."""
    with open(ACTION, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    start = lines.index(f"    - name: {step_name}")
    for index in range(start + 1, len(lines)):
        if STEP_RE.match(lines[index]):
            break
        match = re.match(r"^        path: (.*)$", lines[index])
        if not match:
            continue
        if match.group(1) != "|":
            return [match.group(1)]
        block = []
        for line in lines[index + 1:]:
            if not line.startswith("          "):
                break
            block.append(line.strip())
        return block
    return []


def read_steps(path):
    """Returns {step name: {key: first-line value, "env": {name: value}, "with": {key: value}}}."""
    steps, step, key = {}, None, None
    with open(path, encoding="utf-8") as handle:
        for line in handle.read().splitlines():
            match = STEP_RE.match(line)
            if match:
                step = {"env": {}, "with": {}}
                steps[match.group(1)] = step
                continue
            if step is None or line.strip().startswith("#"):
                continue
            match = KEY_RE.match(line)
            if match:
                key = match.group(1)
                if key not in ("env", "with"):
                    step[key] = match.group(2)
            elif key in ("env", "with") and line.startswith("        ") and not line.startswith("          "):
                name, value = line.strip().split(":", 1)
                step[key][name] = value.strip()
    return steps


def action_inputs(path):
    names, inside = [], False
    with open(path, encoding="utf-8") as handle:
        for line in handle.read().splitlines():
            if line == "inputs:":
                inside = True
            elif inside and line and not line.startswith(" "):
                break
            elif inside:
                match = INPUT_RE.match(line)
                if match:
                    names.append(match.group(1))
    return names


class ActionWiringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.steps = read_steps(ACTION)

    def test_no_step_calls_setup_php_directly(self):
        for name, step in self.steps.items():
            with self.subTest(step=name):
                self.assertNotIn("shivammathur/setup-php", step.get("uses", ""))

    def test_setup_and_audit_come_from_this_repository(self):
        self.assertEqual(self.steps[SETUP_STEP]["uses"], "$/php-composer-setup")
        self.assertEqual(self.steps[AUDIT_STEP]["uses"], "$/php-composer-scan")
        for name in (SETUP_STEP, AUDIT_STEP):
            with self.subTest(step=name):
                self.assertEqual(self.steps[name]["with"]["dry-run"], "${{ inputs.dry-run }}")
                self.assertNotIn("if", self.steps[name])

    def test_steps_pass_only_declared_inputs(self):
        self.assertLessEqual(set(self.steps[SETUP_STEP]["with"]), set(action_inputs(SETUP_ACTION)))
        self.assertLessEqual(set(self.steps[AUDIT_STEP]["with"]), set(action_inputs(SCAN_ACTION)))

    def test_audit_maps_the_blocking_severities(self):
        passed = self.steps[AUDIT_STEP]["with"]
        self.assertEqual(passed["blocking-severities"], "${{ inputs.audit-blocking-severities }}")
        self.assertEqual(passed["working-directory"], "${{ inputs.path }}")

    def test_setup_maps_the_dependency_inputs(self):
        step = self.steps[SETUP_STEP]
        self.assertEqual(step["id"], "setup")
        self.assertEqual(step["with"]["dependency-versions"], "${{ inputs.dependency-versions }}")
        self.assertEqual(step["with"]["unset-platform-php"], "${{ inputs.unset-platform-php }}")

    def test_update_with_is_passed_through_to_the_setup_step(self):
        step = self.steps[SETUP_STEP]
        self.assertEqual(step["with"]["update-with"], "${{ inputs.update-with }}")

    def test_both_actions_document_the_lowest_dependency_versions(self):
        for path in (ACTION, SETUP_ACTION):
            with self.subTest(action=path), open(path, encoding="utf-8") as handle:
                text = handle.read()
                self.assertIn("--prefer-lowest --prefer-stable", text)

    def test_expect_majors_reaches_only_the_plan_step(self):
        plan = self.steps["Check the inputs and plan the checks"]
        self.assertEqual(plan["env"]["EXPECT_MAJORS"], "${{ inputs.expect-majors }}")
        for name, step in self.steps.items():
            if name == "Check the inputs and plan the checks":
                continue
            values = " ".join([*step["env"].values(), *step["with"].values()])
            with self.subTest(step=name):
                self.assertNotIn("inputs.expect-majors", values)

    def test_composer_auth_reaches_only_the_setup_step(self):
        for name, step in self.steps.items():
            if name == SETUP_STEP:
                continue
            values = " ".join([*step["env"].values(), *step["with"].values()])
            with self.subTest(step=name):
                self.assertNotIn("inputs.composer-auth", values)

    def test_order_is_setup_audit_checks(self):
        names = list(self.steps)
        self.assertLess(names.index(SETUP_STEP), names.index(AUDIT_STEP))
        self.assertLess(names.index(AUDIT_STEP), names.index(RUN_STEP))

    def test_tool_cache_uses_actions_cache_pinned_by_sha(self):
        self.assertRegex(self.steps[CACHE_STEP]["uses"], r"^actions/cache@[0-9a-f]{40} # v\d+\.\d+\.\d+$")

    def test_tool_cache_key_runs_only_when_planned_and_not_in_a_dry_run(self):
        step = self.steps[CACHE_KEY_STEP]
        self.assertEqual(step["id"], "tool-cache")
        self.assertEqual(step["if"], "${{ inputs.dry-run != 'true' && steps.plan.outputs.tool-cache-prefix != '' }}")
        self.assertEqual(step["env"], {"PLAN_FILE": "${{ steps.plan.outputs.plan-file }}"})
        self.assertIn('check.py" cache-key', step["run"])

    def test_tool_cache_runs_only_with_a_key_and_not_in_a_dry_run(self):
        self.assertEqual(
            self.steps[CACHE_STEP]["if"],
            "${{ inputs.dry-run != 'true' && steps.tool-cache.outputs.key != '' }}",
        )

    def test_tool_cache_takes_its_values_from_the_plan_and_the_key_step_only(self):
        self.assertEqual(self.steps[CACHE_STEP]["with"], {
            "path": "${{ steps.plan.outputs.tool-cache-path-lines }}",
            "key": "${{ steps.tool-cache.outputs.key }}",
            "restore-keys": "${{ steps.tool-cache.outputs.restore-keys }}",
        })

    def test_tool_cache_paths_reaches_only_the_plan_step(self):
        self.assertEqual(self.steps[PLAN_STEP]["env"]["TOOL_CACHE_PATHS"], "${{ inputs.tool-cache-paths }}")
        for name, step in self.steps.items():
            if name == PLAN_STEP:
                continue
            values = " ".join([*step["env"].values(), *step["with"].values()])
            with self.subTest(step=name):
                self.assertNotIn("inputs.tool-cache-paths", values)

    def test_tool_cache_key_follows_the_install_and_precedes_the_restore(self):
        names = list(self.steps)
        self.assertLess(names.index(SETUP_STEP), names.index(AUDIT_STEP))
        self.assertLess(names.index(AUDIT_STEP), names.index(CACHE_KEY_STEP))
        self.assertLess(names.index(CACHE_KEY_STEP), names.index(CACHE_STEP))
        self.assertLess(names.index(CACHE_STEP), names.index(RUN_STEP))

    def test_bc_inputs_reach_only_the_two_bc_steps(self):
        for name, step in self.steps.items():
            values = " ".join([*step["env"].values(), *step["with"].values()])
            with self.subTest(step=name):
                if name in (BC_PLAN_STEP, BC_STEP):
                    self.assertEqual(
                        {key: step["env"][key] for key in ("BC_CHECK", "BC_BASELINE", "BC_MODE", "BC_DEV_DEPENDENCIES")},
                        {
                            "BC_CHECK": "${{ inputs.bc-check }}",
                            "BC_BASELINE": "${{ inputs.bc-baseline }}",
                            "BC_MODE": "${{ inputs.bc-mode }}",
                            "BC_DEV_DEPENDENCIES": "${{ inputs.bc-dev-dependencies }}",
                        },
                    )
                else:
                    for bc_input in ("inputs.bc-check", "inputs.bc-baseline", "inputs.bc-mode", "inputs.bc-dev-dependencies"):
                        self.assertNotIn(bc_input, values)

    def test_bc_runs_only_when_asked_and_not_in_a_dry_run(self):
        step = self.steps[BC_STEP]
        self.assertEqual(step["id"], "bc")
        self.assertEqual(step["if"], "${{ inputs.dry-run != 'true' && inputs.bc-check == 'true' }}")
        self.assertNotIn("if", self.steps[BC_PLAN_STEP])
        with open(ACTION, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn('scripts/bc.py" run', text)
        self.assertIn('scripts/bc.py" plan', text)

    def test_bc_never_continues_on_error(self):
        with open(ACTION, encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("continue-on-error", text)
        self.assertNotIn("|| true", text)

    def test_bc_precedes_the_checks_and_installs_nothing_in_the_library(self):
        names = list(self.steps)
        self.assertLess(names.index(SETUP_STEP), names.index(BC_STEP))
        self.assertLess(names.index(BC_STEP), names.index(RUN_STEP))
        self.assertLess(names.index(BC_PLAN_STEP), names.index(SETUP_STEP))
        with open(ACTION, encoding="utf-8") as handle:
            self.assertIn('--work-dir="$RUNNER_TEMP/php-library-check-bc"', handle.read())

    def test_bc_outputs_come_from_the_bc_step(self):
        with open(ACTION, encoding="utf-8") as handle:
            text = handle.read()
        for output in ("bc-report", "bc-baseline", "bc-mode", "bc-breaks", "bc-result"):
            with self.subTest(output=output):
                self.assertIn(f"value: ${{{{ steps.bc.outputs.{output} }}}}", text)

    def test_bc_inputs_have_safe_defaults(self):
        self.assertTrue({"bc-check", "bc-baseline", "bc-mode", "bc-dev-dependencies"} <= set(action_inputs(ACTION)))
        with open(ACTION, encoding="utf-8") as handle:
            text = handle.read()
        self.assertRegex(text, r'  bc-check:\n(?:    .*\n)*?    default: "false"')
        self.assertRegex(text, r'  bc-mode:\n(?:    .*\n)*?    default: auto')
        self.assertRegex(text, r'  bc-dev-dependencies:\n(?:    .*\n)*?    default: "true"')

    def test_mutation_and_taint_inputs_are_off_by_default(self):
        with open(ACTION, encoding="utf-8") as handle:
            text = handle.read()
        self.assertTrue({*MUTATION_INPUTS, *COVERAGE_INPUTS, "taint"} <= set(action_inputs(ACTION)))
        self.assertRegex(text, r'  mutation:\n(?:    .*\n)*?    default: "false"')
        self.assertRegex(text, r'  taint:\n(?:    .*\n)*?    default: "false"')
        self.assertRegex(text, r'  mutation-min-covered-msi:\n(?:    .*\n)*?    default: "80"')
        self.assertRegex(text, r'  mutation-paths:\n(?:    .*\n)*?    default: ""')
        self.assertRegex(text, r'  mutation-git-diff-base:\n(?:    .*\n)*?    default: ""')

    def test_mutation_and_taint_inputs_are_validated_before_the_setup(self):
        names = list(self.steps)
        self.assertLess(names.index(QUALITY_PLAN_STEP), names.index(SETUP_STEP))
        step = self.steps[QUALITY_PLAN_STEP]
        self.assertNotIn("if", step)
        self.assertEqual(step["env"]["DRY_RUN"], "${{ inputs.dry-run }}")
        with open(ACTION, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn('scripts/mutation.py" plan', text)
        self.assertIn('scripts/taint.py" plan', text)

    def test_mutation_inputs_reach_only_the_plan_and_mutation_steps(self):
        for name, step in self.steps.items():
            values = " ".join([*step["env"].values(), *step["with"].values()])
            with self.subTest(step=name):
                for mutation_input in MUTATION_INPUTS[1:]:
                    if name in (QUALITY_PLAN_STEP, MUTATION_STEP):
                        self.assertIn(f"inputs.{mutation_input}", values)
                    else:
                        self.assertNotIn(f"inputs.{mutation_input}", values)

    def test_the_coverage_check_runs_only_when_asked_and_not_in_a_dry_run(self):
        step = self.steps[COVERAGE_STEP]
        self.assertEqual(step["id"], "coverage")
        self.assertEqual(step["if"], "${{ inputs.dry-run != 'true' && inputs.coverage == 'true' }}")
        # The plan step validates the inputs in a dry run too, so it has no if.
        self.assertNotIn("if", self.steps[COVERAGE_PLAN_STEP])
        with open(ACTION, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("scripts/coverage.py", text)
        # The report is written outside the checkout, like the other reports.
        self.assertIn('--work-dir="$RUNNER_TEMP/php-library-check-coverage"', text)

    def test_the_coverage_inputs_reach_only_the_coverage_steps(self):
        for name, step in self.steps.items():
            values = " ".join([*step["env"].values(), *step["with"].values()])
            with self.subTest(step=name):
                for coverage_input in COVERAGE_INPUTS[1:]:
                    if name in (COVERAGE_PLAN_STEP, COVERAGE_STEP):
                        self.assertIn(f"inputs.{coverage_input}", values)
                    else:
                        self.assertNotIn(f"inputs.{coverage_input}", values)

    def test_only_mutation_and_coverage_set_up_pcov(self):
        """Both checks need a coverage driver; every other job stays on coverage none."""
        self.assertEqual(
            self.steps[SETUP_STEP]["with"]["coverage"],
            "${{ (inputs.mutation == 'true' || inputs.coverage == 'true') && 'pcov' || 'none' }}",
        )

    def test_mutation_and_taint_run_only_when_asked_and_not_in_a_dry_run(self):
        for name, step_id, flag, script in (
            (MUTATION_STEP, "mutation", "mutation", "mutation.py"),
            (TAINT_STEP, "taint", "taint", "taint.py"),
        ):
            with self.subTest(step=name):
                step = self.steps[name]
                self.assertEqual(step["id"], step_id)
                self.assertEqual(step["if"], f"${{{{ inputs.dry-run != 'true' && inputs.{flag} == 'true' }}}}")
                with open(ACTION, encoding="utf-8") as handle:
                    self.assertIn(f'scripts/{script}" run', handle.read())

    def test_mutation_and_taint_run_after_the_checks(self):
        names = list(self.steps)
        self.assertLess(names.index(RUN_STEP), names.index(MUTATION_STEP))
        self.assertLess(names.index(MUTATION_STEP), names.index(MUTATION_UPLOAD_STEP))
        self.assertLess(names.index(MUTATION_UPLOAD_STEP), names.index(TAINT_STEP))
        self.assertLess(names.index(TAINT_STEP), names.index(TAINT_UPLOAD_STEP))

    def test_reports_are_uploaded_by_a_pinned_action_even_after_a_failed_gate(self):
        for name, step_id, output, artifact, files in (
            (MUTATION_UPLOAD_STEP, "mutation", "mutation-report", "php-library-check-mutation",
             ("infection.json", "survivors.txt")),
            (TAINT_UPLOAD_STEP, "taint", "taint-report", "php-library-check-taint", ("psalm-taint.sarif",)),
        ):
            with self.subTest(step=name):
                step = self.steps[name]
                self.assertRegex(step["uses"], r"^actions/upload-artifact@[0-9a-f]{40} # v\d+\.\d+\.\d+$")
                self.assertEqual(step["if"], f"${{{{ !cancelled() && steps.{step_id}.outputs.{output} != '' }}}}")
                self.assertEqual(step["with"]["name"], artifact)
                self.assertEqual(step["with"]["overwrite"], "true")
                # Only the named files of the report directory, never the directory itself.
                self.assertEqual(upload_paths(name), [f"${{{{ steps.{step_id}.outputs.{output} }}}}/{file}" for file in files])

    def test_the_scripts_write_the_uploaded_files(self):
        with open(os.path.join(COMPONENT, "scripts", "mutation.py"), encoding="utf-8") as handle:
            mutation = handle.read()
        with open(os.path.join(COMPONENT, "scripts", "taint.py"), encoding="utf-8") as handle:
            taint = handle.read()
        self.assertIn('report_dir / "infection.json", report_dir / "survivors.txt"', mutation)
        self.assertIn('sarif = report_dir / "psalm-taint.sarif"', taint)

    def test_mutation_and_taint_outputs_come_from_their_steps(self):
        with open(ACTION, encoding="utf-8") as handle:
            text = handle.read()
        for step_id, output in (
            ("mutation", "mutation-result"), ("mutation", "mutation-covered-msi"), ("mutation", "mutation-survivors"),
            ("mutation", "mutation-uncovered"),
            ("taint", "taint-result"), ("taint", "taint-flows"),
        ):
            with self.subTest(output=output):
                self.assertIn(f"value: ${{{{ steps.{step_id}.outputs.{output} }}}}", text)


if __name__ == "__main__":
    unittest.main()
