"""Tests of scripts/check.py: inputs, the scans and the failure rule.

Fixtures live under tests/fixtures. The allowlist below is what a caller
passes in `with:`; the component has no default of its own.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import io
import os
import sys
import tempfile
import time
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


class NonCodeTextTest(unittest.TestCase):
    def test_namespace_looking_text_outside_code_is_not_a_name(self):
        status, log = run("non-code-text")
        self.assertEqual(status, 0, log)
        self.assertIn("0 violations", log)

    def test_regex_literal_with_hex_escapes_is_not_a_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "composer.json").write_text('{"name": "acme/x"}')
            Path(tmp, "src").mkdir()
            Path(tmp, "src", "A.php").write_text("<?php\n$r = preg_match('/[\\x00-\\x20\\x7F]+/', $s);\n$d = \"/[\\x00-\\x20\\x7F]+/\";\n")
            argv = ["run", "--workspace", tmp, "--allowed-packages", "psr/*"]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(check.main(argv), 0)

    def test_real_names_outside_the_allowlist_still_fail(self):
        status, log = run("real-names")
        self.assertEqual(status, 1)
        self.assertIn("src/Real.php:5: imports Acme\\Other\\Imported", log)
        self.assertIn("src/Real.php:6: imports Acme\\OtherFn", log)
        self.assertIn("src/Real.php:8: uses Acme\\Other\\Attr", log)
        self.assertIn("src/Real.php:17: uses Acme\\Other\\Fqn", log)
        self.assertEqual(log.count("not in the allowlist"), 4)  # the heredoc and the string are not hits

    def test_each_kind_of_real_name_fails_alone(self):
        for code in ("use Acme\\Other\\X;", "$a = \\Acme\\Other\\X::f();", "#[\\Acme\\Other\\Attr]\nclass A {}"):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                Path(tmp, "composer.json").write_text('{"name": "acme/x"}')
                Path(tmp, "src").mkdir()
                Path(tmp, "src", "A.php").write_text("<?php\n" + code + "\n")
                argv = ["run", "--workspace", tmp, "--allowed-packages", "psr/*"]
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    self.assertEqual(check.main(argv), 1)
                self.assertIn("src/A.php:2:", buffer.getvalue())

    def test_unterminated_strings_heredocs_and_comments_scan_in_linear_time(self):
        body = "x \\a \\\\ " * 300000
        for opener in ("'", '"', "<<<EOT\n", "<<<'EOT'\n", "/*", "//", "<<<A\n" + "x\n" * 100000):
            with self.subTest(opener=opener[:6]):
                started = time.monotonic()
                masked = check.mask_php("<?php " + opener + body)
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertNotIn("\\a", masked)


class HostNamespaceTest(unittest.TestCase):
    def test_host_classes_fail_without_allowed_namespaces(self):
        status, log = run("host-api")
        self.assertEqual(status, 1)
        for name in ("Host\\Api\\Thing", "host_privacy\\local\\Provider", "Host\\Api\\helper", "Host\\Api\\Output\\Writer", "host_privacy\\Other"):
            self.assertIn(name, log)

    def test_allowed_namespaces_allow_a_name_and_everything_below_it(self):
        status, log = run("host-api", "--allowed-namespaces", "Host\\Api, host_*")
        self.assertEqual(status, 1)
        self.assertEqual(log.count("not in the allowlist"), 1, log)
        self.assertIn("src/Adapter.php:13: uses Acme\\Elsewhere\\X", log)  # only the listed host APIs are allowed

    def test_allowed_namespaces_do_not_allow_a_longer_name(self):
        status, log = run("host-api", "--allowed-namespaces", "Host")
        self.assertEqual(status, 1)
        self.assertIn("host_privacy", log)
        self.assertNotIn("imports Host\\Api", log)

    def test_allowed_namespaces_never_widen_the_composer_checks(self):
        status, log = run("lock-only", "--allowed-namespaces", "Acme*")
        self.assertEqual(status, 1)
        self.assertIn("packages locks acme-io/licensing", log)

    def test_invalid_namespaces_are_refused(self):
        for value in ("Host/Api", "Host\\\\Api", "1Host"):
            with self.subTest(value=value):
                status, log = run("clean", "--allowed-namespaces", value)
                self.assertEqual(status, 1)
                self.assertIn("allowed-namespaces", log)

    def test_a_leading_wildcard_is_refused(self):
        # '*' alone would let every import through and turn the check off.
        for value in ("*", "\\*", "**", "*\\Api", "*_privacy"):
            with self.subTest(value=value):
                status, log = run("host-api", "--allowed-namespaces", value)
                self.assertEqual(status, 1)
                self.assertIn("starts with a wildcard", log)
                self.assertNotIn("violations in", log)

    def test_the_namespaces_callers_use_still_pass(self):
        self.assertEqual(
            check.build_namespaces("core, core_*, message_*, Slim, tool_mfa, Host\\Api, host_*, _private*"),
            ("core", "core_*", "message_*", "slim", "tool_mfa", "host\\api", "host_*", "_private*"),
        )

    def test_the_plan_prints_the_allowed_namespaces(self):
        argv = ["plan", "--workspace", str(FIXTURES / "clean"), "--allowed-packages", ALLOWED, "--allowed-namespaces", "Host\\Api", "--dry-run", "true"]
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(check.main(argv), 0)
        self.assertIn("allowed namespaces: host\\api", buffer.getvalue())


class AllowedImportsTest(unittest.TestCase):
    """allowed-imports narrows what the sources may import, never the runtime lists."""

    def test_without_allowed_imports_a_lock_only_package_stays_importable(self):
        status, log = run("imports-lock-only")
        self.assertEqual(status, 0, log)
        self.assertIn("0 violations", log)

    def test_red_a_lock_only_package_outside_allowed_imports_fails(self):
        status, log = run("imports-lock-only", "--allowed-imports", "acme-io/framework, psr/log")
        self.assertEqual(status, 1)
        self.assertIn("src/Service.php:6: imports Psr\\Container\\ContainerInterface from psr/container, which is not in allowed-imports", log)
        self.assertIn("1 violations", log)
        self.assertNotIn("composer.lock:", log)  # psr/container stays allowed at runtime

    def test_red_an_allowed_import_that_composer_json_does_not_require_fails(self):
        status, log = run("imports-lock-only", "--allowed-imports", "acme-io/*, psr/*")
        self.assertEqual(status, 1)
        self.assertIn("src/Service.php:6: imports Psr\\Container\\ContainerInterface from psr/container, which composer.json does not require directly", log)
        self.assertIn("1 violations", log)

    def test_allowed_imports_never_widen_allowed_packages(self):
        status, log = run("imports-lock-only", "--allowed-imports", "acme-io/framework, psr/log", allowed="psr/*")
        self.assertEqual(status, 1)
        self.assertIn("packages locks acme-io/framework", log)
        self.assertIn("imports Acme\\Framework\\Kernel, which is not in the allowlist", log)

    def test_own_core_and_host_names_stay_allowed(self):
        status, log = run("host-api", "--allowed-imports", "psr/log", "--allowed-namespaces", "Host\\Api, host_*")
        self.assertEqual(status, 1)
        self.assertEqual(log.count("not in the allowlist"), 1, log)
        self.assertIn("uses Acme\\Elsewhere\\X", log)

    def test_without_a_lock_only_required_vendors_of_allowed_imports_count(self):
        self.assertEqual(run("no-lock", "--allowed-imports", "psr/log")[0], 0)
        status, log = run("no-lock", "--allowed-imports", "acme-io/framework")
        self.assertEqual(status, 1)
        self.assertIn("Psr\\Log", log)

    def test_invalid_entries_are_refused(self):
        for value in ("psr", "Vendor\\Name"):
            with self.subTest(value=value):
                status, log = run("clean", "--allowed-imports", value)
                self.assertEqual(status, 1)
                self.assertIn("input allowed-imports", log)

    def test_the_plan_prints_the_allowed_imports(self):
        for value, expected in (("", "allowed imports: every allowed package"), ("PSR/Log", "allowed imports: psr/log")):
            with self.subTest(value=value):
                argv = ["plan", "--workspace", str(FIXTURES / "clean"), "--allowed-packages", ALLOWED, "--allowed-imports", value, "--dry-run", "true"]
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    self.assertEqual(check.main(argv), 0)
                self.assertIn(expected, buffer.getvalue())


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

    def test_non_code_is_blanked_and_lines_are_kept(self):
        text = "html\n<?php a // x\n/* y\nz */ b\n# c\n#[Attr]\n'q\\'r' \"d\" <<<E\nh\nE;\n?>\ntail"
        masked = check.mask_php(text)
        self.assertEqual(masked.count("\n"), text.count("\n"))
        for hidden in ("html", "x", "y", "z", "c", "q", "r", "d", "h", "tail"):
            self.assertNotIn(hidden, masked.replace("<?php", "").replace("Attr", ""), hidden)
        self.assertIn("#[Attr]", masked)
        self.assertIn("a", masked)
        self.assertIn("b", masked)

    def test_a_line_comment_ends_at_the_closing_tag(self):
        masked = check.mask_php("<?php // x ?>html<?php code")
        self.assertIn("code", masked)
        self.assertNotIn("html", masked)
        self.assertNotIn("x", masked.replace("<?php", ""))

    def test_a_heredoc_closes_at_an_indented_identifier_only(self):
        text = "<?php $a = <<<EOT\n  EOTX \\A\\B\n  EOT . \\C\\D;\n"
        masked = check.mask_php(text)
        self.assertNotIn("A", masked.replace("<?php", ""))
        self.assertIn("\\C\\D", masked)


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
