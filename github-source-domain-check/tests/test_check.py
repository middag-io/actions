"""Tests of scripts/check.py: the inputs, what a line yields and the failure rule.

Fixtures live under tests/fixtures. The allowlist is a file of the scanned
repository; the component carries no list of its own.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path

COMPONENT = Path(__file__).resolve().parent.parent
FIXTURES = COMPONENT / "tests" / "fixtures"
sys.path.insert(0, str(COMPONENT / "scripts"))

import check  # noqa: E402


def run(*argv):
    """Runs main() and returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = check.main(list(argv))
        except SystemExit as exit_:
            code = exit_.code
    return code, out.getvalue(), err.getvalue()


class HostsInALine(unittest.TestCase):
    def test_it_reads_the_host_of_a_url_and_the_domain_of_an_e_mail(self):
        line = "see https://docs.example-vendor.com/a or write to head@school.example-vendor.net"
        self.assertEqual(
            check.hosts_in(line),
            ["docs.example-vendor.com", "school.example-vendor.net"],
        )

    def test_it_drops_the_port_the_credentials_and_the_brackets(self):
        self.assertEqual(check.hosts_in("https://user:pw@Host.Example-Vendor.com:8443/x"), ["host.example-vendor.com"])
        self.assertEqual(check.hosts_in("http://[2001:db8::1]:80/"), ["2001:db8::1"])

    def test_it_does_not_read_a_host_written_without_a_scheme(self):
        self.assertEqual(check.hosts_in("the site is portal.example-vendor.com today"), [])

    def test_it_does_not_read_a_scoped_package_version_or_a_dotted_number(self):
        self.assertEqual(check.hosts_in("consume @scope/package@0.18.0 from the registry"), [])
        self.assertEqual(check.hosts_in("the Moodle version is 2026111100.01"), [])

    def test_it_reads_a_host_inside_a_comment(self):
        self.assertEqual(check.hosts_in(" * becomes https://portal.school.test/a"), ["portal.school.test"])


class BuiltInClasses(unittest.TestCase):
    def setUp(self):
        self.allowlist = check.Allowlist(["docs.vendor-one.com", "*.vendor-two.org"])

    def test_it_allows_the_reserved_namespaces_and_their_subdomains(self):
        for host in ("example.com", "example.net", "example.org", "a.example.org", "localhost",
                     "site.test", "x.invalid", "cell.localhost", "thing.example"):
            self.assertTrue(self.allowlist.allows(host), host)

    def test_it_allows_a_host_with_no_dot_and_an_address_no_public_host_answers_on(self):
        for host in ("db", "smocker", "x", "127.0.0.1", "10.0.0.5", "192.168.1.1",
                     "169.254.169.254", "0.0.0.0", "203.0.113.7", "2001:db8::1"):
            self.assertTrue(self.allowlist.allows(host), host)

    def test_it_refuses_a_public_address_and_an_unlisted_domain(self):
        for host in ("9.9.9.9", "200.130.1.5", "school.co", "a.b.net"):
            self.assertFalse(self.allowlist.allows(host), host)

    def test_a_suffix_entry_covers_a_subdomain_and_not_the_name_itself(self):
        self.assertTrue(self.allowlist.allows("api.vendor-two.org"))
        self.assertFalse(self.allowlist.allows("vendor-two.org"))

    def test_each_class_can_be_switched_off(self):
        strict = check.Allowlist([], reserved=False, single_label=False, private_ip=False)
        for host in ("example.org", "db", "127.0.0.1"):
            self.assertFalse(strict.allows(host), host)

    def test_the_reason_names_what_was_refused(self):
        self.assertIn("public IP literal", self.allowlist.reason("9.9.9.9"))
        self.assertIn("single-label host", check.Allowlist([], single_label=False).reason("db"))
        self.assertIn("domain not in the allowlist", self.allowlist.reason("school.co"))


class TheAllowlistFile(unittest.TestCase):
    def test_it_reads_one_entry_a_line_and_drops_the_reason(self):
        self.assertEqual(
            check.read_allowlist(FIXTURES / "basic" / ".domain-allowlist"),
            ["docs.vendor-one.com", "*.vendor-two.org", "198.51.100.9"],
        )

    def test_a_missing_file_is_an_input_error(self):
        with self.assertRaises(check.InputError):
            check.read_allowlist(FIXTURES / "basic" / ".absent")

    def test_an_empty_file_is_an_input_error(self):
        empty = FIXTURES / "basic" / "docs" / "guide.md"
        with self.assertRaises(check.InputError):
            check.read_allowlist(empty.parent / "nothing-here")

    def test_an_entry_in_upper_case_or_with_a_space_is_an_input_error(self):
        path = FIXTURES / "basic" / ".tmp-allowlist"
        try:
            path.write_text("Docs.Vendor.com\n", encoding="utf-8")
            with self.assertRaises(check.InputError):
                check.read_allowlist(path)
            path.write_text("docs.vendor.com extra\n", encoding="utf-8")
            with self.assertRaises(check.InputError):
                check.read_allowlist(path)
        finally:
            path.unlink(missing_ok=True)


class TheScan(unittest.TestCase):
    def test_it_fails_on_the_file_that_names_an_installation_and_reports_file_and_line(self):
        code, out, err = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist"
        )
        self.assertEqual(code, check.EXIT_FAILED)
        self.assertIn("src/dirty.php:2: lms.school-one.net", out)
        self.assertIn("src/dirty.php:3: portal.school-two.co", out)
        self.assertIn("src/dirty.php:4: school-two.co", out)
        self.assertIn("src/dirty.php:5: 9.9.9.9", out)
        self.assertNotIn("src/clean.php", out)
        self.assertNotIn("docs/guide.md", out)
        self.assertIn("4 domain(s) outside the allowlist", err)

    def test_build_output_is_never_read(self):
        code, out, _ = run("run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist")
        self.assertEqual(code, check.EXIT_FAILED)
        self.assertNotIn("build/generated.js", out)

    def test_it_passes_when_the_scanned_paths_hold_nothing_outside_the_allowlist(self):
        code, out, _ = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--scan-paths=src/clean.php\ndocs",
        )
        self.assertEqual(code, 0)
        self.assertIn("every domain in the scanned files is in the allowlist", out)

    def test_an_excluded_path_is_not_read(self):
        code, _, _ = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--exclude-paths=src/dirty.php",
        )
        self.assertEqual(code, 0)

    def test_a_missing_allowlist_file_stops_the_run_before_it_scans(self):
        code, _, err = run("run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.absent")
        self.assertEqual(code, check.EXIT_INPUT)
        self.assertIn("allowlist file not found", err)

    def test_a_scan_path_that_does_not_exist_stops_the_run(self):
        code, _, err = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--scan-paths=absent",
        )
        self.assertEqual(code, check.EXIT_INPUT)
        self.assertIn("path to scan not found", err)

    def test_a_boolean_input_that_is_not_true_or_false_stops_the_run(self):
        code, _, err = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--allow-reserved=yes",
        )
        self.assertEqual(code, check.EXIT_INPUT)
        self.assertIn("allow-reserved must be true or false", err)


class ThePlan(unittest.TestCase):
    def test_it_reports_what_it_would_scan_and_scans_nothing(self):
        code, out, _ = run(
            "plan", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--dry-run=true",
        )
        self.assertEqual(code, 0)
        self.assertIn("allowlist: .domain-allowlist (3 entries)", out)
        self.assertIn("built-in: reserved=true single-label=true private-ip=true", out)
        self.assertIn("dry run: the scan does not run", out)
        self.assertNotIn("dirty.php", out)


if __name__ == "__main__":
    unittest.main()
