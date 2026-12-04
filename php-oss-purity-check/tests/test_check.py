"""Tests of scripts/check.py: inputs, the scans and the failure rule.

Fixtures live under tests/fixtures. The denylists below are what a caller
passes in `with:`; the component has no default of its own.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import check  # noqa: E402

FIXTURES = HERE / "fixtures"
PACKAGES = "acme-io/core,acme-io/licensing,acme-io/dev-tools"
BINARIES = "acme-dev-tools"
NAMESPACES = "Acme\\Core,Acme\\Licensing,Acme\\DevTools"


def run(fixture, *extra, packages=PACKAGES, binaries=BINARIES, namespaces=NAMESPACES):
    argv = ["run", "--workspace", str(FIXTURES / fixture), "--forbidden-packages", packages,
            "--forbidden-binaries", binaries, "--forbidden-namespaces", namespaces, *extra]
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        status = check.main(argv)
    return status, buffer.getvalue()


class FixtureTest(unittest.TestCase):
    def test_fail_forbidden_package_in_composer_json_require_dev(self):
        status, log = run("require-dev")
        self.assertEqual(status, 1)
        self.assertIn("composer.json:8: require-dev declares the forbidden package acme-io/dev-tools", log)

    def test_fail_script_calls_binary_without_the_package_declared(self):
        status, log = run("script-binary")
        self.assertEqual(status, 1)
        self.assertIn("composer.json:7: script build:schema calls the forbidden binary acme-dev-tools", log)
        self.assertIn("script check:schema calls the forbidden binary acme-dev-tools", log)
        self.assertNotIn("forbidden package", log)

    def test_fail_classes_file_imports_forbidden_namespace(self):
        status, log = run("classes-import")
        self.assertEqual(status, 1)
        self.assertIn("classes/Service.php:5: uses the forbidden namespace Acme\\Core", log)

    def test_fail_forbidden_package_only_in_composer_lock(self):
        status, log = run("lock-only")
        self.assertEqual(status, 1)
        self.assertIn("composer.lock:8: packages locks the forbidden package acme-io/licensing", log)
        self.assertNotIn("composer.json:", log)

    def test_fail_binary_in_bin_and_in_a_workflow(self):
        status, log = run("bin-and-workflow")
        self.assertEqual(status, 1)
        self.assertIn("bin/build.sh:2: calls the forbidden binary acme-dev-tools", log)
        self.assertIn(".github/workflows/ci.yml:5: calls the forbidden binary acme-dev-tools", log)

    def test_pass_caller_workflow_that_lists_the_binary_in_with(self):
        status, log = run("workflow-with-input")
        self.assertEqual(status, 0, log)
        self.assertIn("0 violations", log)

    def test_fail_workflow_run_single_line(self):
        status, log = run("workflow-run-single")
        self.assertEqual(status, 1)
        self.assertIn(".github/workflows/ci.yml:6: calls the forbidden binary acme-dev-tools", log)

    def test_fail_workflow_run_block_continuation_line(self):
        status, log = run("workflow-run-block")
        self.assertEqual(status, 1)
        self.assertIn(".github/workflows/ci.yml:9: calls the forbidden binary acme-dev-tools", log)
        self.assertEqual(log.count("calls the forbidden binary"), 1)

    def test_pass_workflow_binary_only_in_comment_or_step_name(self):
        status, log = run("workflow-comment-name")
        self.assertEqual(status, 0, log)

    def test_namespaces_and_packages_never_scan_workflows(self):
        status, log = run("workflow-run-single", binaries="", packages="acme-dev-tools", namespaces="Acme\\Core")
        self.assertEqual(status, 0, log)

    def test_pass_clean_fixture_with_the_boundary_named_in_prose(self):
        status, log = run("clean")
        self.assertEqual(status, 0)
        self.assertIn("0 violations", log)

    def test_pass_wordpress_boilerplate_shape(self):
        status, log = run("wp-boilerplate")
        self.assertEqual(status, 0, log)
        self.assertIn("0 violations", log)


class InputTest(unittest.TestCase):
    def test_all_empty_lists_are_refused(self):
        status, log = run("clean", packages="", binaries=" ", namespaces="")
        self.assertEqual(status, 1)
        self.assertIn("all empty", log)

    def test_a_single_list_is_enough(self):
        self.assertEqual(run("lock-only", packages=PACKAGES, binaries="", namespaces="")[0], 1)
        self.assertEqual(run("classes-import", packages="", binaries="", namespaces=NAMESPACES)[0], 1)

    def test_packages_are_regexes_matched_on_the_whole_name(self):
        status, log = run("lock-only", packages="acme-io/.*", binaries="", namespaces="")
        self.assertEqual(status, 1)
        self.assertIn("acme-io/licensing", log)
        self.assertEqual(run("lock-only", packages="acme-io/lic", binaries="", namespaces="")[0], 0)

    def test_grouped_package_regex_catches_every_fixture_that_fails(self):
        grouped = "acme-io/(core|licensing|dev-tools)"
        for fixture in ("require-dev", "lock-only"):
            with self.subTest(fixture=fixture):
                self.assertEqual(run(fixture, packages=grouped, binaries="", namespaces="")[0], 1)
        for fixture in ("clean", "wp-boilerplate"):
            with self.subTest(fixture=fixture):
                self.assertEqual(run(fixture, packages=grouped, binaries="", namespaces="")[0], 0)

    def test_invalid_inputs_are_refused(self):
        for options, message in (
            ({"packages": "acme-io/(core"}, "forbidden-packages"),
            ({"binaries": "vendor/bin/tool"}, "forbidden-binaries"),
            ({"namespaces": "Acme-Core"}, "forbidden-namespaces"),
            ({"namespaces": "Acme\\\\Core"}, "forbidden-namespaces"),
        ):
            with self.subTest(options=options):
                status, log = run("clean", **options)
                self.assertEqual(status, 1)
                self.assertIn(message, log)

    def test_path_stays_in_the_checkout_and_holds_composer_json(self):
        for value, message in (("..", "leaves the checkout"), ("/tmp", "relative"), ("clean/src", "no composer.json")):
            with self.subTest(path=value):
                status, log = run("clean", "--path", value)
                self.assertEqual(status, 1)
                self.assertIn(message, log)

    def test_source_directories_are_configurable(self):
        status, _ = run("classes-import", "--source-directories", "src")
        self.assertEqual(status, 0)
        status, _ = run("classes-import", "--source-directories", "classes")
        self.assertEqual(status, 1)
        status, log = run("classes-import", "--source-directories", "../x")
        self.assertEqual(status, 1)
        self.assertIn("source-directories", log)

    def test_path_selects_a_subdirectory(self):
        argv = ["run", "--workspace", str(FIXTURES), "--path", "lock-only", "--forbidden-packages", PACKAGES]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(argv), 1)


class MatchTest(unittest.TestCase):
    def test_namespace_matches_a_prefix_and_a_doubled_string_but_not_a_longer_name(self):
        pattern = check.compile_namespaces(["Acme\\Core"])[0]
        for text in ("use Acme\\Core\\Kernel;", "namespace \\Acme\\Core;", "'Acme\\\\Core\\\\Kernel'"):
            with self.subTest(text=text):
                self.assertTrue(pattern.search(text))
        for text in ("use Acme\\CoreExtra\\Kernel;", "use Acme\\WpBoilerplate\\Core\\Kernel;", "use XAcme\\Core;"):
            with self.subTest(text=text):
                self.assertFalse(pattern.search(text))

    def test_binary_matches_a_whole_word_only(self):
        pattern = check.compile_binaries(["acme-dev-tools"])[0]
        self.assertTrue(pattern.search("vendor/bin/acme-dev-tools build"))
        self.assertFalse(pattern.search("acme-dev-tools-extra build"))
        self.assertFalse(pattern.search("my-acme-dev-tools"))


class OutputTest(unittest.TestCase):
    def test_outputs_and_summary_are_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            output, summary = os.path.join(tmp, "out"), os.path.join(tmp, "summary")
            status, _ = run("lock-only", "--github-output", output, "--summary-file", summary)
            self.assertEqual(status, 1)
            self.assertEqual(Path(output).read_text(), "violations=1\nscanned-files=2\n")
            self.assertIn("composer.lock:8: packages locks the forbidden package acme-io/licensing", Path(summary).read_text())
            status, _ = run("clean", "--summary-file", summary)
            self.assertIn("No violation in", Path(summary).read_text())

    def test_dry_run_plan_scans_nothing(self):
        argv = ["plan", "--workspace", str(FIXTURES / "require-dev"), "--forbidden-packages", PACKAGES, "--dry-run", "true"]
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(check.main(argv), 0)
        self.assertIn("would scan:", buffer.getvalue())
        self.assertNotIn("violations", buffer.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(check.main([*argv[:-1], "maybe"]), 1)


if __name__ == "__main__":
    unittest.main()
