"""Tests of scripts/check.py: the plan and gate decisions (unit) and the script as the action runs it.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "check.py"
SPEC = importlib.util.spec_from_file_location("check", SCRIPT)
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)


def run_script(*args):
    with tempfile.TemporaryDirectory() as tmp:
        out, summary = os.path.join(tmp, "out"), os.path.join(tmp, "summary")
        done = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), f"--github-output={out}", f"--summary-file={summary}", *args],
            capture_output=True, text=True, check=False,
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

    def test_one_bad_job_fails_the_whole_gate(self):
        ok, _ = check.gate("plan:success:true\nchecks:failure:true\npurity:skipped:false")
        self.assertFalse(ok)

    def test_rejects_malformed_input(self):
        for raw in ("", "\n", "checks:success", "checks:success:true:x", "checks:weird:true",
                    "checks:success:yes", "Checks:success:true", "a:success:true\na:success:true"):
            with self.subTest(raw=raw), self.assertRaises(check.CheckError):
                check.gate(raw)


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


if __name__ == "__main__":
    unittest.main()
