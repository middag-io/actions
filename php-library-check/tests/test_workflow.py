"""Tests of the family CI pipeline workflow php-library-ci.yml.

Checks that the workflow only composes composite actions of this repository,
that each of its steps passes only inputs that the action declares, that
ci-required needs the required jobs and never bc-report, that every job asks
for contents: read only, that every checkout drops its credentials, that the
composer-auth secret appears only in a step, and that third-party actions are
pinned by full SHA.

The file is read with a small reader for its layout (two-space indentation),
standard library only.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENT = os.path.dirname(HERE)
ROOT = os.path.dirname(COMPONENT)
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "php-library-ci.yml")
COMPOSED = {"php-library-check", "php-oss-purity-check", "php-composer-setup", "github-release-tag-pending-check", "php-library-ci-check"}
# Pure decision steps: they run in a dry run too, so they take no dry-run input.
PURE = {"php-library-ci-check"}
# Required unconditionally: the gate takes the result of each of these.
REQUIRED_JOBS = {"plan", "changes", "checks", "lowest", "highest", "purity", "purity-red-fixture", "mutation", "taint", "coverage", "release-tag-pending"}
# Required only in block mode, so the gate line of this job is not the plain form.
CONDITIONALLY_REQUIRED = {"bc-report"}
# Opt-in jobs of php-library-check: each input is off by default.
OPT_IN = {"mutation": "mutation", "taint": "taint", "coverage": "coverage"}


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read().splitlines()


def code_lines(lines):
    return [line for line in lines if line.strip() and not line.strip().startswith("#")]


def action_inputs(component):
    names, in_inputs = set(), False
    for line in code_lines(read(os.path.join(ROOT, component, "action.yml"))):
        if re.match(r"^\S", line):
            in_inputs = line.startswith("inputs:")
        elif in_inputs:
            match = re.match(r"^  ([a-z-]+):$", line)
            if match:
                names.add(match.group(1))
    return names


def workflow_inputs(lines):
    names, in_inputs = set(), False
    for line in lines:
        if re.match(r"^    [a-z]+:", line):
            in_inputs = line.startswith("    inputs:")
        elif in_inputs and re.match(r"^      ([a-z-]+):$", line):
            names.add(line.strip()[:-1])
    return names


def jobs(lines):
    """Returns {job id: list of its lines}."""
    result, job, in_jobs = {}, None, False
    for line in lines:
        if re.match(r"^\S", line):
            in_jobs = line.startswith("jobs:")
            continue
        match = re.match(r"^  ([a-z-]+):$", line)
        if in_jobs and match:
            job = match.group(1)
            result[job] = []
        elif in_jobs and job:
            result[job].append(line)
    return result


def composed_steps(job_lines):
    """Returns [(component, [with keys])] of the "uses: $/<component>" steps."""
    steps, current, in_with = [], None, False
    for line in job_lines:
        match = re.match(r"^\s+uses: \$/([a-z0-9-]+)\s*$", line)
        if match:
            current = (match.group(1), [])
            steps.append(current)
            in_with = False
        elif current and re.match(r"^        with:\s*$", line):
            in_with = True
        elif current and in_with:
            key = re.match(r"^          ([a-z-]+):", line)
            if key:
                current[1].append(key.group(1))
            else:
                in_with = False
    return steps


class PhpLibraryCiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lines = code_lines(read(WORKFLOW))
        cls.jobs = jobs(cls.lines)

    def test_jobs_are_the_documented_ones(self):
        self.assertEqual(set(self.jobs), REQUIRED_JOBS | CONDITIONALLY_REQUIRED | {"ci-required"})

    def test_it_only_composes_actions_of_this_repository(self):
        for line in self.lines:
            match = re.match(r"^\s+uses: (\S+)", line)
            if not match:
                continue
            value = match.group(1)
            if value.startswith("$/"):
                self.assertIn(value[2:], COMPOSED)
            else:
                self.assertRegex(value, r"^actions/checkout@[0-9a-f]{40}$")

    def test_third_party_actions_are_pinned_with_a_version_comment(self):
        for line in read(WORKFLOW):
            match = re.match(r"^\s+uses: (?!\$/)(\S+)(.*)$", line)
            if match:
                self.assertRegex(match.group(1), r"@[0-9a-f]{40}$")
                self.assertRegex(match.group(2), r"^\s+# v[0-9]+\.[0-9]+\.[0-9]+$")

    def test_each_step_passes_only_inputs_of_its_action(self):
        count = 0
        for job, body in self.jobs.items():
            for component, keys in composed_steps(body):
                count += 1
                self.assertTrue(keys, job)
                self.assertLessEqual(set(keys), action_inputs(component), job)
                if component not in PURE:
                    self.assertIn("dry-run", keys, job)
        self.assertEqual(count, 15)

    def test_the_inputs_of_the_workflow_reach_a_job(self):
        text = "\n".join(self.lines)
        names = workflow_inputs(self.lines)
        self.assertIn("full-matrix", names)
        for name in names:
            self.assertIn("inputs." + name, text, name)

    def test_ci_required_needs_the_required_jobs_and_bc_report(self):
        needs, in_needs = set(), False
        for line in self.jobs["ci-required"]:
            if re.match(r"^    needs:\s*$", line):
                in_needs = True
            elif in_needs:
                match = re.match(r"^      - ([a-z-]+)$", line)
                if not match:
                    break
                needs.add(match.group(1))
        self.assertEqual(needs, REQUIRED_JOBS | CONDITIONALLY_REQUIRED)

    def test_every_job_asks_for_contents_read_only(self):
        self.assertIn("permissions: {}", self.lines)
        for job, body in self.jobs.items():
            self.assertIn("    permissions:", body, job)
            index = body.index("    permissions:")
            self.assertEqual(body[index + 1], "      contents: read", job)
            self.assertFalse(body[index + 2].startswith("      "), job)

    def test_every_checkout_drops_its_credentials_and_three_read_the_history(self):
        text = "\n".join(self.lines)
        self.assertEqual(text.count("uses: actions/checkout@"), text.count("persist-credentials: false"))
        for job in ("bc-report", "release-tag-pending", "changes", "mutation"):
            self.assertIn("          fetch-depth: 0", self.jobs[job], job)
        for job in ("checks", "lowest", "highest", "purity", "taint"):
            self.assertNotIn("          fetch-depth: 0", self.jobs[job], job)

    def test_the_secret_appears_only_in_the_with_of_a_step(self):
        secret_lines = [line for line in self.lines if "secrets." in line]
        self.assertEqual(len(secret_lines), 7)
        for line in secret_lines:
            self.assertEqual(
                line.strip(),
                "composer-auth: ${{ !inputs.dry-run && secrets.composer-auth || '' }}",
            )
        self.assertNotIn("inherit", "\n".join(self.lines))

    def test_jobs_with_the_secret_have_a_concurrency_group_of_their_own(self):
        for job, body in self.jobs.items():
            if any("secrets." in line for line in body):
                self.assertIn("    concurrency:", body, job)
                group = [line for line in body if line.startswith("      group: ")]
                self.assertEqual(len(group), 1, job)
                self.assertIn("php-library-ci-", group[0], job)

    def test_bc_report_and_the_pending_release_guard_are_optional(self):
        self.assertIn("    if: ${{ inputs.bc-check }}", self.jobs["bc-report"])
        self.assertIn(
            "    if: ${{ inputs.release-tag-guard && github.event_name == 'pull_request' }}",
            self.jobs["release-tag-pending"],
        )

    def input_block(self, name):
        start = self.lines.index(f"      {name}:")
        block = []
        for line in self.lines[start + 1:]:
            if re.match(r"^      [a-z-]+:$", line) or not line.startswith("        "):
                break
            block.append(line.strip())
        return block

    def test_the_purity_job_runs_by_default_and_only_an_explicit_opt_out_skips_it(self):
        self.assertIn("    if: ${{ inputs.purity }}", self.jobs["purity"])
        block = self.input_block("purity")
        self.assertIn("type: boolean", block)
        self.assertIn("default: true", block)
        # no condition on allowed-packages: an empty list must fail inside the action, never skip the job
        conditions = [line for line in self.jobs["purity"] if line.startswith("    if:")]
        self.assertEqual(conditions, ["    if: ${{ inputs.purity }}"])

    def test_the_audit_severities_reach_the_gating_jobs_and_default_to_critical(self):
        block = self.input_block("audit-blocking-severities")
        self.assertIn("type: string", block)
        self.assertIn("default: critical", block)
        line = "          audit-blocking-severities: ${{ inputs.audit-blocking-severities }}"
        for job in ("checks", "lowest", "highest"):
            self.assertIn(line, self.jobs[job], job)
        # bc-report is a report, not a gate: it keeps the default of the action
        for component, keys in composed_steps(self.jobs["bc-report"]):
            self.assertNotIn("audit-blocking-severities", keys)

    def test_the_heavy_jobs_skip_a_docs_only_pull_request(self):
        for job in ("checks", "lowest", "highest"):
            body = "\n".join(self.jobs[job])
            self.assertIn("    needs: [plan, changes]", body, job)
            self.assertIn("needs.changes.outputs.docs-only != 'true'", re.search(r"^    if: .*$", body, re.M).group(0), job)
        for job in ("purity", "release-tag-pending", "bc-report"):
            self.assertNotIn("docs-only", "\n".join(self.jobs[job]), job)

    def test_the_changes_job_reads_the_history_only_when_it_has_something_to_diff(self):
        body = "\n".join(self.jobs["changes"])
        self.assertIn(
            "        if: ${{ github.event_name == 'pull_request' && inputs.docs-only-paths != '' && !inputs.dry-run }}", body)
        self.assertIn("mode: changes", body)
        self.assertIn("docs-only-paths: ${{ inputs.docs-only-paths }}", body)
        self.assertIn("docs-only: ${{ steps.changes.outputs.docs-only }}", body)
        block = self.input_block("docs-only-paths")
        self.assertIn('default: ""', block)

    def test_ci_required_accepts_a_skip_of_the_heavy_jobs_only_on_docs_only(self):
        body = "\n".join(self.jobs["ci-required"])
        self.assertIn("changes:${{ needs.changes.result }}:true", body)
        self.assertIn("checks:${{ needs.checks.result }}:${{ needs.changes.outputs.docs-only != 'true' }}", body)
        self.assertIn("purity:${{ needs.purity.result }}:${{ inputs.purity }}", body)

    def test_the_full_matrix_adds_the_highest_job_only(self):
        # highest-full-matrix-only (default true) keeps it to the full matrix.
        self.assertIn("    if: ${{ (inputs.full-matrix || !inputs.highest-full-matrix-only) && needs.changes.outputs.docs-only != 'true' }}", self.jobs["highest"])
        self.assertIn("    if: ${{ inputs.lowest && needs.changes.outputs.docs-only != 'true' }}", self.jobs["lowest"])
        self.assertIn("          dependency-versions: highest", self.jobs["highest"])
        self.assertIn("          dependency-versions: lowest", self.jobs["lowest"])

    def test_per_job_expectations_never_reach_the_checks_job(self):
        checks = "\n".join(self.jobs["checks"])
        for name in ("expect-majors-highest", "expect-majors-lowest", "update-with-highest"):
            self.assertNotIn(name, checks, name)
        self.assertIn("          expect-majors: ${{ inputs.expect-majors }}", self.jobs["checks"])
        self.assertIn(
            "          expect-majors: ${{ inputs.expect-majors-highest != '' && inputs.expect-majors-highest || inputs.expect-majors }}",
            self.jobs["highest"],
        )
        self.assertIn("          update-with: ${{ inputs.update-with-highest }}", self.jobs["highest"])
        self.assertIn("          expect-majors: ${{ inputs.expect-majors-lowest }}", self.jobs["lowest"])

    def test_purity_reads_the_host_namespaces_and_its_red_fixture_is_gated(self):
        purity = "\n".join(self.jobs["purity"])
        self.assertIn("allowed-namespaces: ${{ inputs.allowed-namespaces }}", purity)
        for job in ("purity", "purity-red-fixture"):
            with self.subTest(job=job):
                self.assertIn("allowed-imports: ${{ inputs.allowed-imports }}", "\n".join(self.jobs[job]))
        self.assertIn("if: ${{ inputs.purity-install }}", purity)
        self.assertNotIn("secrets.", purity)
        self.assertNotIn("secrets.", "\n".join(self.jobs["purity-red-fixture"]))
        red = self.jobs["purity-red-fixture"]
        self.assertIn("    if: ${{ inputs.purity && inputs.purity-red-fixture != '' }}", red)
        self.assertIn("        continue-on-error: true", red)
        self.assertIn("          mode: red-fixture", red)
        gate = "\n".join(self.jobs["ci-required"])
        self.assertIn(
            "purity-red-fixture:${{ needs.purity-red-fixture.result }}:${{ inputs.purity && inputs.purity-red-fixture != '' }}",
            gate,
        )

    def test_the_workflow_holds_no_script(self):
        for line in self.lines:
            self.assertNotRegex(line, r"^\s+(- )?run:", line)

    def test_the_gate_lists_every_required_job_with_the_condition_of_its_job(self):
        body = "\n".join(self.jobs["ci-required"])
        gate = dict(re.findall(r"^            ([a-z-]+):\$\{\{ needs\.[a-z-]+\.result \}\}:(.*)$", body, re.M))
        self.assertEqual(set(gate), REQUIRED_JOBS)
        self.assertEqual(gate["plan"], "true")
        self.assertEqual(gate["changes"], "true")
        for job in ("checks", "lowest", "highest", "purity", "purity-red-fixture", "mutation", "taint", "coverage", "release-tag-pending"):
            condition = re.search(r"^    if: \$\{\{ (.*) \}\}$", "\n".join(self.jobs[job]), re.M).group(1)
            self.assertEqual(gate[job], "${{ " + condition + " }}", job)

    def test_the_gate_requires_bc_report_only_in_block_mode(self):
        """Report mode keeps the old behaviour: the job may fail without failing ci-required.

        The gate fails a job whose result is a failure whatever its enabled
        flag says, so the line must report "skipped" when the job is not
        required, and only then take its real result. The last field tells a
        tool error from a break, so a failed job without a result is an error.
        """
        body = "\n".join(self.jobs["ci-required"])
        line = re.search(r"^            bc-report:(.*)$", body, re.M).group(1)
        required = "inputs.bc-check && needs.bc-report.outputs.bc-mode != 'report'"
        self.assertEqual(
            line,
            "${{ (" + required + ") && needs.bc-report.result || 'skipped' }}:${{ " + required + " }}"
            ":${{ needs.bc-report.result == 'failure' && needs.bc-report.outputs.bc-result != 'break' && 'tool-error' || '' }}",
        )

    def test_the_coverage_job_measures_once_on_its_own_php_version(self):
        text = "\n".join(self.jobs["coverage"])
        # The suite runs inside the coverage step, never a second time before it.
        self.assertIn('          test-script: ""', text)
        self.assertIn('          coverage: "true"', text)
        self.assertIn("          coverage-floor: ${{ inputs.coverage-floor }}", text)
        self.assertIn(
            "          php-version: ${{ inputs.coverage-php != '' && inputs.coverage-php || inputs.static-checks-php }}",
            text,
        )

    def test_the_release_tag_guard_takes_the_release_please_file_locations(self):
        text = "\n".join(self.jobs["release-tag-pending"])
        self.assertIn("manifest-file: ${{ inputs.release-manifest-file }}", text)
        self.assertIn("config-file: ${{ inputs.release-config-file }}", text)

    def test_mutation_and_taint_inputs_are_off_by_default(self):
        for name in OPT_IN:
            block = self.input_block(name)
            self.assertIn("type: boolean", block, name)
            self.assertIn("default: false", block, name)
        msi = self.input_block("mutation-min-covered-msi")
        self.assertIn("type: number", msi)
        self.assertIn("default: 80", msi)
        paths = self.input_block("mutation-paths")
        self.assertIn("type: string", paths)
        self.assertIn('default: ""', paths)

    def test_the_default_threshold_matches_the_action(self):
        action = "\n".join(read(os.path.join(COMPONENT, "action.yml")))
        self.assertRegex(action, r'  mutation-min-covered-msi:\n(?:    .*\n)*?    default: "80"')

    def test_mutation_and_taint_jobs_run_only_when_asked_and_skip_docs_only(self):
        for job, name in OPT_IN.items():
            body = self.jobs[job]
            self.assertIn(f"    if: ${{{{ inputs.{name} && needs.changes.outputs.docs-only != 'true' }}}}", body, job)
            self.assertIn("    needs: changes", body, job)
            # One PHP version: static-checks-php, or an override that falls back to it.
            php_version = [line for line in body if line.startswith("          php-version: ")]
            self.assertEqual(len(php_version), 1, job)
            self.assertIn("inputs.static-checks-php", php_version[0], job)
            self.assertIn('          static-checks: "false"', body, job)
            self.assertIn('          test-script: ""', body, job)
            self.assertIn(f'          {name}: "true"', body, job)
            self.assertIn("    concurrency:", body, job)

    def test_only_the_mutation_job_turns_mutation_on_and_only_the_taint_job_turns_taint_on(self):
        for job, body in self.jobs.items():
            for component, keys in composed_steps(body):
                if component != "php-library-check":
                    continue
                self.assertEqual("mutation" in keys, job == "mutation", job)
                self.assertEqual("taint" in keys, job == "taint", job)
                mutation_keys = {key for key in keys if key.startswith("mutation-")}
                self.assertEqual(bool(mutation_keys), job == "mutation", job)

    def test_the_mutation_job_takes_its_inputs_and_diffs_against_the_pull_request_base(self):
        body = "\n".join(self.jobs["mutation"])
        self.assertIn("mutation-min-covered-msi: ${{ inputs.mutation-min-covered-msi }}", body)
        self.assertIn("mutation-paths: ${{ inputs.mutation-paths }}", body)
        self.assertIn(
            "mutation-git-diff-base: ${{ github.base_ref != '' && format('origin/{0}', github.base_ref) || '' }}", body)

    def test_the_workflow_exposes_the_mutation_and_taint_results(self):
        text = "\n".join(self.lines)
        for output, job in (("mutation-result", "mutation"), ("mutation-covered-msi", "mutation"),
                            ("mutation-survivors", "mutation"), ("mutation-uncovered", "mutation"),
                            ("taint-result", "taint"), ("taint-flows", "taint")):
            self.assertIn(f"value: ${{{{ jobs.{job}.outputs.{output} }}}}", text, output)
            self.assertIn(f"      {output}: ${{{{ steps.{job}.outputs.{output} }}}}", self.jobs[job], output)

    def test_no_expression_in_a_run_block(self):
        in_run = False
        for line in read(WORKFLOW):
            if re.match(r"^\s+run: \|\s*$", line):
                in_run = True
                continue
            if in_run and line.strip() and not line.startswith("          "):
                in_run = False
            if in_run:
                self.assertNotIn("${{", line)


if __name__ == "__main__":
    unittest.main()
