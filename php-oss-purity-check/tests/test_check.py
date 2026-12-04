"""Tests of scripts/check.py: inputs, the scans and the failure rule.

Fixtures live under tests/fixtures. The allowlist below is what a caller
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
ALLOWED = "psr/*,acme-io/framework,acme-io/ui,acme-io/wordpress,composer/installers"


def run(fixture, *extra, allowed=ALLOWED):
    argv = ["run", "--workspace", str(FIXTURES / fixture), "--allowed-packages", allowed, *extra]
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        status = check.main(argv)
    return status, buffer.getvalue()


class FixtureTest(unittest.TestCase):
    def test_fail_package_outside_the_allowlist_in_composer_json_require(self):
        status, log = run("require-dev")
        self.assertEqual(status, 1)
        self.assertIn("composer.json:5: require declares acme-io/dev-tools, which is not in the allowlist", log)
        self.assertNotIn("phpunit", log)  # require-dev is not checked

    def test_fail_classes_file_imports_a_namespace_outside_the_allowlist(self):
        status, log = run("classes-import")
        self.assertEqual(status, 1)
        self.assertIn("classes/Service.php:5: imports Acme\\Core\\Kernel, which is not in the allowlist", log)

    def test_fail_package_only_in_composer_lock(self):
        status, log = run("lock-only")
        self.assertEqual(status, 1)
        self.assertIn("composer.lock:", log)
        self.assertIn("packages locks acme-io/licensing, which is not in the allowlist", log)
        self.assertNotIn("composer.json:", log)

    def test_group_use_fqn_and_dev_package_namespaces(self):
        status, log = run("fqn-and-groups")
        self.assertEqual(status, 1)
        self.assertIn("src/Mixed.php:6: imports Acme\\Licensing, which is not in the allowlist", log)
        self.assertIn("src/Mixed.php:15: uses Acme\\DevTools\\Runner, which is not in the allowlist", log)
        self.assertEqual(log.count("not in the allowlist"), 2)  # comments, relative and own names are not hits

    def test_pass_clean_fixture_with_the_boundary_named_in_prose(self):
        status, log = run("clean")
        self.assertEqual(status, 0, log)
        self.assertIn("0 violations", log)

    def test_pass_wordpress_boilerplate_shape(self):
        status, log = run("wp-boilerplate")
        self.assertEqual(status, 0, log)
        self.assertIn("0 violations", log)

    def test_wordpress_boilerplate_fails_when_the_framework_leaves_the_allowlist(self):
        status, log = run("wp-boilerplate", allowed="composer/*,psr/*")
        self.assertEqual(status, 1)
        self.assertIn("composer.json:", log)
        self.assertIn("packages locks acme-io/framework", log)
        self.assertIn("src/Core/Example.php:7: imports Acme\\Framework\\Kernel", log)

    def test_pass_without_a_lock_core_global_and_vendor_namespaces(self):
        status, log = run("no-lock")
        self.assertEqual(status, 0, log)

    def test_without_a_lock_a_namespace_of_another_vendor_fails(self):
        status, log = run("classes-import", allowed="psr/*")
        self.assertEqual(status, 1)
        self.assertIn("imports Acme\\Core\\Kernel", log)


class InputTest(unittest.TestCase):
    def test_empty_allowlist_is_refused_and_names_the_opt_out(self):
        for value in ("", " , "):
            with self.subTest(value=value):
                status, log = run("clean", allowed=value)
                self.assertEqual(status, 1)
                self.assertIn("allowed-packages is empty", log)
                self.assertIn("purity: false", log)

    def test_invalid_entries_are_refused(self):
        for value in ("psr", "Vendor\\Name"):
            with self.subTest(value=value):
                status, log = run("clean", allowed=value)
                self.assertEqual(status, 1)
                self.assertIn("allowed-packages", log)

    def test_globs_match_the_whole_name_ignoring_case(self):
        status, log = run("lock-only", allowed="psr/*")
        self.assertEqual(status, 1)
        self.assertIn("acme-io/licensing", log)
        self.assertEqual(run("lock-only", allowed="psr/*,ACME-IO/*")[0], 0)
        self.assertEqual(run("lock-only", allowed="psr/log,acme-io/lic")[0], 1)

    def test_platform_entries_are_ignored(self):
        self.assertEqual(run("no-lock", allowed="psr/log")[0], 0)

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
        argv = ["run", "--workspace", str(FIXTURES), "--path", "lock-only", "--allowed-packages", "psr/*"]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(argv), 1)


class MatchTest(unittest.TestCase):
    def test_namespace_matches_a_prefix_as_itself_or_a_parent_but_not_a_longer_name(self):
        for name in ("Psr\\Log", "Psr\\Log\\LoggerInterface", "psr\\log\\x"):
            with self.subTest(name=name):
                self.assertTrue(check.namespace_allowed(name, ["Psr\\Log"], []))
        for name in ("Psr\\LogExtra\\X", "Other\\Psr\\Log", "Acme\\Core"):
            with self.subTest(name=name):
                self.assertFalse(check.namespace_allowed(name, ["Psr\\Log"], []))

    def test_imported_names(self):
        self.assertEqual(check.imported_names("A\\B\\{C, D as E}"), ["A\\B"])
        self.assertEqual(check.imported_names("function A\\b".replace("function ", "")), ["A\\b"])
        self.assertEqual(check.imported_names("A\\B as C, D\\E"), ["A\\B", "D\\E"])
        self.assertEqual(check.imported_names("DateTime"), [])

    def test_comments_are_blanked_and_lines_are_kept(self):
        text = "a // x\n/* y\nz */ b\n# c\n#[Attr]\n"
        blanked = check.blank_comments(text)
        self.assertEqual(blanked.count("\n"), text.count("\n"))
        self.assertNotIn("x", blanked)
        self.assertIn("#[Attr]", blanked)


class OutputTest(unittest.TestCase):
    def test_outputs_and_summary_are_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            output, summary = os.path.join(tmp, "out"), os.path.join(tmp, "summary")
            status, _ = run("lock-only", "--github-output", output, "--summary-file", summary)
            self.assertEqual(status, 1)
            self.assertEqual(Path(output).read_text(), "violations=1\nscanned-files=2\n")
            self.assertIn("packages locks acme-io/licensing, which is not in the allowlist", Path(summary).read_text())
            status, _ = run("clean", "--summary-file", summary)
            self.assertIn("No violation in", Path(summary).read_text())

    def test_dry_run_plan_scans_nothing(self):
        argv = ["plan", "--workspace", str(FIXTURES / "require-dev"), "--allowed-packages", ALLOWED, "--dry-run", "true"]
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(check.main(argv), 0)
        self.assertIn("would scan:", buffer.getvalue())
        self.assertNotIn("violations", buffer.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(check.main([*argv[:-1], "maybe"]), 1)


if __name__ == "__main__":
    unittest.main()
