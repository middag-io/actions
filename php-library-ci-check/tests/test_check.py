"""Tests of scripts/check.py: the plan and gate decisions (unit) and the script as the action runs it.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "check.py"
SPEC = importlib.util.spec_from_file_location("check", SCRIPT)
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)


def run_script(*args, cwd=None):
    with tempfile.TemporaryDirectory() as tmp:
        out, summary = os.path.join(tmp, "out"), os.path.join(tmp, "summary")
        done = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), f"--github-output={out}", f"--summary-file={summary}", *args],
            capture_output=True, text=True, check=False, cwd=cwd,
        )
        read = lambda p: Path(p).read_text() if os.path.exists(p) else ""
        return done.returncode, done.stdout, read(out), read(summary)


class PlanTest(unittest.TestCase):
    def test_plans_lists_and_lowest_version(self):
        out = check.plan('["8.4","8.3","8.10"]', "", "8.4")
        self.assertEqual(out["php-versions"], '["8.4","8.3","8.10"]')
        self.assertEqual(out["php-versions-highest"], out["php-versions"])
        self.assertEqual(out["lowest-php-version"], "8.3")

    def test_highest_list_is_kept_when_set(self):
        out = check.plan('["8.3","8.4"]', '["8.5"]', "8.3")
        self.assertEqual(out["php-versions-highest"], '["8.5"]')

    def test_rejects_invalid_lists(self):
        for raw in ("", "not json", "[]", '["8"]', '[8.3]', '["8.3","8.3"]', '{"a":"8.3"}', '["8.3 "]'):
            with self.subTest(raw=raw), self.assertRaises(check.CheckError):
                check.plan(raw, "", "8.3")
        with self.assertRaises(check.CheckError):
            check.plan('["8.3"]', "bad", "8.3")

    def test_static_checks_php_must_be_in_the_matrix(self):
        with self.assertRaises(check.CheckError):
            check.plan('["8.3","8.4"]', "", "8.2")


class GateTest(unittest.TestCase):
    def test_success_and_disabled_skips_pass(self):
        ok, _ = check.gate("plan:success:true\nlowest:skipped:false\n")
        self.assertTrue(ok)

    def test_enabled_skip_fails(self):
        ok, report = check.gate("checks:skipped:true")
        self.assertFalse(ok)
        self.assertIn("skipped although enabled", report[0])

    def test_failure_and_cancelled_fail_even_when_disabled(self):
        for result in ("failure", "cancelled"):
            for enabled in ("true", "false"):
                with self.subTest(result=result, enabled=enabled):
                    ok, _ = check.gate(f"checks:{result}:{enabled}")
                    self.assertFalse(ok)

    def test_a_tool_error_fails_the_gate_and_is_named_apart_from_a_finding(self):
        with redirect_stdout(io.StringIO()) as out:
            ok, report = check.gate("bc-report:failure:true:tool-error")
        self.assertFalse(ok)
        self.assertEqual(report, ["bc-report: tool error"])
        self.assertIn("::error::job bc-report did not finish its check: a tool error, not a finding", out.getvalue())

        with redirect_stdout(io.StringIO()) as out:
            ok, report = check.gate("bc-report:failure:true:")
        self.assertFalse(ok)
        self.assertEqual(report, ["bc-report: failure"])
        self.assertNotIn("tool error", out.getvalue())

    def test_a_tool_error_of_a_job_that_is_not_required_is_never_silent(self):
        with redirect_stdout(io.StringIO()) as out:
            ok, report = check.gate("bc-report:skipped:false:tool-error")
        self.assertTrue(ok)
        self.assertEqual(report, ["bc-report: tool error (not required)"])
        self.assertIn("::warning::job bc-report did not finish", out.getvalue())

    def test_a_cause_does_not_change_another_result(self):
        self.assertFalse(check.gate("bc-report:cancelled:true:tool-error")[0])
        self.assertFalse(check.gate("bc-report:skipped:true:tool-error")[0])
        with self.assertRaises(check.CheckError):
            check.gate("bc-report:failure:true:flaky")

    def test_one_bad_job_fails_the_whole_gate(self):
        ok, _ = check.gate("plan:success:true\nchecks:failure:true\npurity:skipped:false")
        self.assertFalse(ok)

    def test_rejects_malformed_input(self):
        for raw in ("", "\n", "checks:success", "checks:success:true:x", "checks:weird:true",
                    "checks:success:yes", "Checks:success:true", "a:success:true\na:success:true"):
            with self.subTest(raw=raw), self.assertRaises(check.CheckError):
                check.gate(raw)


class GateScenarioTest(unittest.TestCase):
    """The enabled flags the php-library-ci workflow computes, as the gate reads them."""

    def test_purity_skipped_without_the_opt_out_fails(self):
        ok, report = check.gate("plan:success:true\npurity:skipped:true")
        self.assertFalse(ok)
        self.assertIn("purity: skipped although enabled", report[1])

    def test_purity_skipped_with_the_opt_out_passes(self):
        self.assertTrue(check.gate("plan:success:true\npurity:skipped:false")[0])

    def test_purity_failure_fails_with_the_opt_out_too(self):
        self.assertFalse(check.gate("purity:failure:false")[0])

    def test_docs_only_skips_pass_only_when_the_changes_job_said_so(self):
        docs_only = "changes:success:true\nchecks:skipped:false\nlowest:skipped:false\nhighest:skipped:false"
        self.assertTrue(check.gate(docs_only)[0])
        not_docs_only = "changes:success:true\nchecks:skipped:true"
        self.assertFalse(check.gate(not_docs_only)[0])

    def test_a_failed_changes_job_fails_the_gate(self):
        # docs-only is empty then, so the workflow keeps every job enabled
        self.assertFalse(check.gate("changes:failure:true\nchecks:skipped:true")[0])


class DocsOnlyTest(unittest.TestCase):
    PATTERNS = ["docs/**", "**/*.md", "LICENSE"]

    def docs_only(self, *files):
        return check.is_docs_only(list(files), self.PATTERNS)

    def test_documentation_files_are_docs_only(self):
        self.assertTrue(self.docs_only("README.md"))
        self.assertTrue(self.docs_only("docs/guide/index.html", "CHANGELOG.md", "src/NOTES.md", "LICENSE"))

    def test_one_other_file_makes_the_change_not_docs_only(self):
        self.assertFalse(self.docs_only("README.md", "src/Service.php"))
        self.assertFalse(self.docs_only("docs/a.md", ".github/workflows/ci.yml"))
        self.assertFalse(self.docs_only("README.md", "composer.json"))

    def test_no_changed_file_is_not_docs_only(self):
        self.assertFalse(self.docs_only())

    def test_segments_do_not_cross_directories_without_a_double_star(self):
        self.assertFalse(check.is_docs_only(["docs/a/b.md"], ["docs/*.md"]))
        self.assertTrue(check.is_docs_only(["docs/b.md"], ["docs/*.md"]))
        self.assertFalse(check.is_docs_only(["xdocs/b.md"], ["docs/**"]))
        self.assertFalse(check.is_docs_only(["docs"], ["docs/**/x"]))

    def test_double_star_matches_zero_or_more_directories(self):
        self.assertTrue(check.is_docs_only(["a.md", "x/a.md", "x/y/a.md"], ["**/*.md"]))
        self.assertTrue(check.is_docs_only(["docs/a.txt"], ["docs/**"]))
        self.assertTrue(check.is_docs_only(["docs/x/y/a.txt"], ["docs/**/a.txt"]))

    def test_patterns_are_validated(self):
        for raw in ("**", "*", "**/*", "/etc/**", "../x", "a b", "docs/[ab].md"):
            with self.subTest(raw=raw), self.assertRaises(check.CheckError):
                check.parse_patterns(raw)
        self.assertEqual(check.parse_patterns("docs/**, **/*.md\nLICENSE"), ["docs/**", "**/*.md", "LICENSE"])
        self.assertEqual(check.parse_patterns(""), [])

    def test_many_long_segments_match_in_linear_time(self):
        started = time.monotonic()
        path = "/".join(["a" * 50] * 2000)
        check.is_docs_only([path], ["**/**/**/**/*.md"])
        self.assertLess(time.monotonic() - started, 2.0)

    def test_only_a_pull_request_with_patterns_can_be_docs_only(self):
        files = ["README.md"]
        got = lambda *a: check.detect_changes(*a, files=files)["docs-only"]
        self.assertEqual(got("**/*.md", "pull_request", "main", "false"), "true")
        self.assertEqual(got("**/*.md", "push", "main", "false"), "false")
        self.assertEqual(got("", "pull_request", "main", "false"), "false")
        self.assertEqual(got("**/*.md", "pull_request", "main", "true"), "false")
        with self.assertRaises(check.CheckError):
            got("**/*.md", "pull_request", "main", "maybe")


class ChangesGitTest(unittest.TestCase):
    ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.git("init", "-q", "-b", "main")
        self.write("src/a.php", "<?php\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("switch", "-q", "-c", "topic")

    def git(self, *args):
        return subprocess.run(["git", "-C", self.tmp.name, *args], check=True, capture_output=True, text=True,
                              env=self.ENV).stdout

    def write(self, name, text):
        path = Path(self.tmp.name, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, *names):
        for name in names:
            self.write(name, "changed\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")

    def docs_only(self, event="pull_request"):
        code, _out, output, _summary = run_script(
            "--mode=changes", "--docs-only-paths=docs/**, **/*.md", f"--event-name={event}", "--base-ref=main",
            cwd=self.tmp.name)
        self.assertEqual(code, 0)
        return output.strip()

    def test_a_docs_only_branch(self):
        self.commit("README.md", "docs/a/b.html")
        self.assertEqual(self.docs_only(), "docs-only=true")

    def test_a_branch_with_a_source_change(self):
        self.commit("README.md", "src/a.php")
        self.assertEqual(self.docs_only(), "docs-only=false")

    def test_a_source_file_moved_into_docs_is_not_docs_only(self):
        self.write("src/a.php", "<?php\n// a source file long enough to be detected as a rename\n" * 20)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "grow")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        Path(self.tmp.name, "docs").mkdir()
        self.git("mv", "src/a.php", "docs/a.md")
        self.git("commit", "-q", "-m", "move")
        self.assertEqual(self.docs_only(), "docs-only=false")

    def test_a_branch_without_changes(self):
        self.assertEqual(self.docs_only(), "docs-only=false")

    def test_a_push_is_never_docs_only(self):
        self.commit("README.md")
        self.assertEqual(self.docs_only("push"), "docs-only=false")

    def test_a_missing_base_fails_and_names_the_fetch_depth(self):
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        code, stdout, _out, _summary = run_script(
            "--mode=changes", "--docs-only-paths=**/*.md", "--event-name=pull_request", "--base-ref=main",
            cwd=self.tmp.name)
        self.assertEqual(code, 1)
        self.assertIn("fetch-depth: 0", stdout)


class ScriptTest(unittest.TestCase):
    def test_plan_writes_outputs(self):
        code, _, out, _ = run_script("--mode=plan", '--php-versions=["8.3","8.4"]', "--static-checks-php=8.3")
        self.assertEqual(code, 0)
        self.assertIn('php-versions=["8.3","8.4"]\n', out)
        self.assertIn("lowest-php-version=8.3\n", out)

    def test_plan_error_exits_one(self):
        code, stdout, out, _ = run_script("--mode=plan", "--php-versions=[]", "--static-checks-php=8.3")
        self.assertEqual(code, 1)
        self.assertIn("::error::", stdout)
        self.assertEqual(out, "")

    def test_gate_exit_status_and_summary(self):
        code, _, _, summary = run_script("--mode=gate", "--jobs=plan:success:true\nlowest:skipped:false")
        self.assertEqual(code, 0)
        self.assertIn("lowest: skipped (disabled)", summary)
        code, stdout, _, _ = run_script("--mode=gate", "--jobs=plan:success:true\nchecks:cancelled:true")
        self.assertEqual(code, 1)
        self.assertIn("::error::job checks did not succeed: cancelled", stdout)

    def test_gate_without_jobs_fails(self):
        code, _, _, _ = run_script("--mode=gate")
        self.assertEqual(code, 1)


class RedFixtureTest(unittest.TestCase):
    def test_a_failure_with_violations_passes(self):
        self.assertIn("2 violations", check.red_fixture("failure", "2", "0", "false"))
        self.assertIn("2 violations", check.red_fixture("failure", "2", "2", "false"))

    def test_a_check_that_passed_the_fixture_fails(self):
        with self.assertRaisesRegex(check.CheckError, "did not fail"):
            check.red_fixture("success", "0", "0", "false")

    def test_a_failure_without_a_count_fails(self):
        for violations in ("", "x"):
            with self.assertRaisesRegex(check.CheckError, "without a violation count"):
                check.red_fixture("failure", violations, "0", "false")

    def test_zero_violations_fails(self):
        with self.assertRaisesRegex(check.CheckError, "no violation"):
            check.red_fixture("failure", "0", "0", "false")

    def test_a_count_other_than_the_expected_one_fails(self):
        with self.assertRaisesRegex(check.CheckError, "expected 2"):
            check.red_fixture("failure", "3", "2", "false")

    def test_a_dry_run_requires_valid_inputs(self):
        self.assertIn("dry run", check.red_fixture("success", "", "2", "true"))
        with self.assertRaisesRegex(check.CheckError, "refused its inputs"):
            check.red_fixture("failure", "", "2", "true")

    def test_invalid_inputs_are_refused(self):
        with self.assertRaisesRegex(check.CheckError, "expected-violations"):
            check.red_fixture("failure", "1", "-1", "false")
        with self.assertRaisesRegex(check.CheckError, "step-outcome"):
            check.red_fixture("bogus", "1", "0", "false")

    def test_the_script_exits_by_the_decision(self):
        code, stdout, _, summary = run_script("--mode=red-fixture", "--step-outcome=failure", "--violations=2", "--expected-violations=2")
        self.assertEqual(code, 0)
        self.assertIn("Red fixture", summary)
        code, stdout, _, _ = run_script("--mode=red-fixture", "--step-outcome=success", "--violations=0")
        self.assertEqual(code, 1)
        self.assertIn("::error::", stdout)


if __name__ == "__main__":
    unittest.main()
