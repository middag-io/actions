"""Tests of scripts/check.py: the inputs, what a line yields and the failure rule.

Fixtures live under tests/fixtures. The allowlist is a file of the scanned
repository; the component carries no list of its own.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import contextlib
import io
import json
import sys
import tempfile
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
            [host for host, _ in check.hosts_in(line)],
            ["docs.example-vendor.com", "school.example-vendor.net"],
        )

    def test_it_gives_the_column_the_host_starts_at_counted_from_one(self):
        line = "url https://docs.example-vendor.com/a"
        self.assertEqual(check.hosts_in(line), [("docs.example-vendor.com", 13)])

    def test_it_drops_the_port_the_credentials_and_the_brackets(self):
        self.assertEqual(
            [host for host, _ in check.hosts_in("https://user:pw@Host.Example-Vendor.com:8443/x")],
            ["host.example-vendor.com"],
        )
        self.assertEqual([host for host, _ in check.hosts_in("http://[2001:db8::1]:80/")], ["2001:db8::1"])

    def test_it_does_not_read_a_host_written_without_a_scheme(self):
        self.assertEqual(check.hosts_in("the site is portal.example-vendor.com today"), [])

    def test_it_does_not_read_a_scoped_package_version_or_a_dotted_number(self):
        self.assertEqual(check.hosts_in("consume @scope/package@0.18.0 from the registry"), [])
        self.assertEqual(check.hosts_in("the Moodle version is 2026111100.01"), [])

    def test_it_reads_a_host_inside_a_comment(self):
        self.assertEqual(
            [host for host, _ in check.hosts_in(" * becomes https://portal.school.test/a")],
            ["portal.school.test"],
        )


class HostsTheReviewFound(unittest.TestCase):
    """Forms of a host that used to pass unread."""

    def hosts(self, line):
        return [host for host, _ in check.hosts_in(line)]

    def test_it_reads_a_url_whose_slashes_are_json_escaped(self):
        self.assertEqual(self.hosts('{"url":"https:\\/\\/portal.example-vendor.net\\/x"}'), ["portal.example-vendor.net"])

    def test_it_reads_an_idn_whole_and_in_its_idna_form(self):
        self.assertEqual(self.hosts("https://münchen.example-vendor.de/"), ["xn--mnchen-3ya.example-vendor.de"])
        self.assertEqual(self.hosts("write to a@münchen-vendor.de"), ["münchen-vendor.de".encode("idna").decode()])
        self.assertEqual(self.hosts("https://x.xn--p1ai/"), ["x.xn--p1ai"])

    def test_an_underscore_does_not_cut_the_host_down_to_a_single_label(self):
        self.assertEqual(self.hosts("https://my_app.example-vendor.net/"), ["my_app.example-vendor.net"])

    def test_a_query_after_the_host_is_not_read_as_its_credentials(self):
        self.assertEqual(
            self.hosts("https://portal.example-vendor.net?email=a@example.org"),
            ["portal.example-vendor.net", "example.org"],
        )

    def test_a_retina_asset_name_is_not_an_e_mail(self):
        self.assertEqual(self.hosts("background: url(icon@2x.png), url(logo@1.5x.webp)"), [])


class BuiltInClasses(unittest.TestCase):
    def setUp(self):
        self.allowlist = check.Allowlist(["docs.vendor-one.com", "*.vendor-two.org"])

    def test_it_allows_the_reserved_namespaces_and_their_subdomains(self):
        for host in ("example.com", "example.net", "example.org", "a.example.org", "localhost",
                     "site.test", "x.invalid", "cell.localhost", "thing.example",
                     "printer.local", "worker.alt"):
            self.assertTrue(self.allowlist.allows(host), host)

    def test_case_and_a_trailing_root_dot_do_not_make_a_reserved_name_fail(self):
        for raw in ("https://Example.com/x", "https://Moodle.Example.com/x",
                    "https://PINNED.example./x", "https://blocked.example./x"):
            hosts = [host for host, _ in check.hosts_in(raw)]
            self.assertTrue(hosts, raw)
            for host in hosts:
                self.assertTrue(self.allowlist.allows(host), f"{raw} -> {host}")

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
        self.assertIn("public IP literal", check.Allowlist.reason("9.9.9.9"))
        self.assertIn("single-label host", check.Allowlist.reason("db"))
        self.assertIn("not an allowed domain", check.Allowlist.reason("school.co"))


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


class TheAllowlistRules(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".domain-allowlist"
            path.write_text(text, encoding="utf-8")
            return check.read_allowlist(path)

    def test_a_suffix_entry_of_a_whole_top_level_domain_is_an_input_error(self):
        with self.assertRaisesRegex(check.InputError, "not a top-level one"):
            self.read("*.com  # every .com\n")

    def test_an_entry_without_its_reason_is_an_input_error(self):
        with self.assertRaisesRegex(check.InputError, "needs its reason"):
            self.read("docs.vendor-one.com\n")
        with self.assertRaisesRegex(check.InputError, "needs its reason"):
            self.read("docs.vendor-one.com   #   \n")


class TheScanReadsWhatItUsedToSkip(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / ".domain-allowlist").write_text("docs.vendor-one.com  # a dependency\n", encoding="utf-8")

    def tearDown(self):
        self.folder.cleanup()

    def put(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def scan(self, *extra):
        return run("run", f"--path={self.root}", "--allowlist-file=.domain-allowlist", "--format=plain", *extra)

    def test_a_file_that_is_not_utf_8_is_still_read(self):
        self.put("tests/fixture.csv", "nome;email\nJosé;jose@portal.example-vendor.net\n".encode("latin-1"))
        code, out, _ = self.scan()
        self.assertEqual(code, check.EXIT_FAILED)
        self.assertIn("tests/fixture.csv:2: portal.example-vendor.net", out)

    def test_a_file_with_a_nul_byte_is_binary_and_not_read(self):
        self.put("cli/tool.bin", b"\x00\x01 head@portal.example-vendor.net \xff\xfe\n")
        self.put("cli/tool.phar", b"<?php // head@portal.example-vendor.net\n")
        code, out, _ = self.scan()
        self.assertEqual(code, 0, out)

    def test_a_fixture_folder_called_vendor_or_dist_is_read(self):
        self.put("tests/fixtures/vendor/a.php", b"<?php // head@portal.example-vendor.net\n")
        self.put("tests/fixtures/dist/b.js", b"// https://lms.example-vendor.net/\n")
        code, out, _ = self.scan()
        self.assertEqual(code, check.EXIT_FAILED)
        self.assertIn("tests/fixtures/vendor/a.php", out)
        self.assertIn("tests/fixtures/dist/b.js", out)

    def test_a_dependency_folder_beside_a_manifest_is_not_read(self):
        self.put("composer.json", b"{}")
        self.put("vendor/pkg/a.php", b"<?php // https://lms.example-vendor.net/\n")
        self.put("packages/ui/package.json", b"{}")
        self.put("packages/ui/node_modules/x/i.js", b"// https://lms.example-vendor.net/\n")
        code, out, _ = self.scan()
        self.assertEqual(code, 0, out)

    def test_a_baseline_entry_of_a_file_the_run_did_not_read_is_not_stale(self):
        self.put("src/a.php", b"<?php // https://lms.example-vendor.net/\n")
        self.put("src/b.php", b"<?php // nothing here\n")
        self.put(".baseline.json", json.dumps({"entries": [
            {"path": "src/a.php", "literal": "lms.example-vendor.net", "reason": "a digest is computed from it"},
        ]}).encode())
        code, out, _ = self.scan("--baseline-file=.baseline.json", "--scan-paths=src/b.php")
        self.assertEqual(code, 0, out)

    def test_a_scan_path_outside_the_repository_is_an_input_error(self):
        code, _, err = self.scan("--scan-paths=..")
        self.assertEqual(code, check.EXIT_INPUT)
        self.assertIn("outside the repository", err)


class TheScan(unittest.TestCase):
    def test_it_fails_on_the_file_that_names_an_installation_and_annotates_the_line(self):
        code, out, err = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist"
        )
        self.assertEqual(code, check.EXIT_FAILED)
        self.assertIn("::error file=src/dirty.php,line=2,col=53::lms.school-one.net is not an allowed domain.", out)
        self.assertIn("::error file=src/dirty.php,line=3,", out)
        self.assertIn("::error file=src/dirty.php,line=4,", out)
        self.assertIn("9.9.9.9 is a public IP literal", out)
        self.assertNotIn("src/clean.php", out)
        self.assertNotIn("docs/guide.md", out)
        self.assertIn("4 domain(s) outside the allowlist", err)

    def test_every_hit_carries_the_name_to_write_instead(self):
        _, out, _ = run("run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist")
        for line in out.splitlines():
            self.assertRegex(line, r"Use (a reserved one|a documentation address):")

    def test_the_plain_format_is_the_same_sentence_without_the_github_prefix(self):
        _, out, _ = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist", "--format=plain"
        )
        self.assertIn(
            "src/dirty.php:2: lms.school-one.net is not an allowed domain -> use a reserved one:",
            out,
        )
        self.assertNotIn("::error", out)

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


class TheBaseline(unittest.TestCase):
    PATH = FIXTURES / "basic" / ".tmp-baseline.json"

    def tearDown(self):
        self.PATH.unlink(missing_ok=True)

    def write(self, payload):
        self.PATH.write_text(json.dumps(payload), encoding="utf-8")

    def test_an_entry_keyed_by_path_and_literal_takes_its_hit_away(self):
        self.write({"entries": [
            {"path": "src/dirty.php", "literal": "lms.school-one.net", "reason": "a digest is computed from it"},
            {"path": "src/dirty.php", "literal": "portal.school-two.co", "reason": "published by an outside source"},
            {"path": "src/dirty.php", "literal": "school-two.co", "reason": "published by an outside source"},
            {"path": "src/dirty.php", "literal": "9.9.9.9", "reason": "the address the vendor documents"},
        ]})
        code, out, _ = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--baseline-file=.tmp-baseline.json",
        )
        self.assertEqual(code, 0)
        self.assertIn("every domain in the scanned files is in the allowlist", out)

    def test_an_entry_that_matches_nothing_fails_so_the_file_only_shrinks(self):
        self.write({"entries": [{"path": "src/gone.php", "literal": "left.example-vendor.com", "reason": "x"}]})
        code, out, _ = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--baseline-file=.tmp-baseline.json",
        )
        self.assertEqual(code, check.EXIT_FAILED)
        self.assertIn("baseline entry matches nothing; remove it", out)

    def test_an_entry_without_a_written_reason_is_an_input_error(self):
        self.write({"entries": [{"path": "src/dirty.php", "literal": "school-two.co", "reason": "  "}]})
        code, _, err = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--baseline-file=.tmp-baseline.json",
        )
        self.assertEqual(code, check.EXIT_INPUT)
        self.assertIn("needs a non-empty reason", err)

    def test_a_missing_or_broken_baseline_file_stops_the_run(self):
        code, _, err = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--baseline-file=.absent.json",
        )
        self.assertEqual(code, check.EXIT_INPUT)
        self.assertIn("baseline file not found", err)
        self.PATH.write_text("{nope", encoding="utf-8")
        code, _, err = run(
            "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--baseline-file=.tmp-baseline.json",
        )
        self.assertEqual(code, check.EXIT_INPUT)
        self.assertIn("not valid JSON", err)


class TheJobSummary(unittest.TestCase):
    def test_it_writes_a_table_of_what_failed(self):
        summary = FIXTURES / "basic" / ".tmp-summary.md"
        try:
            run(
                "run", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
                f"--summary-file={summary}",
            )
            text = summary.read_text(encoding="utf-8")
            self.assertIn("| File | Line | Found | Use instead |", text)
            self.assertIn("| `src/dirty.php` | 2 | `lms.school-one.net` |", text)
        finally:
            summary.unlink(missing_ok=True)


class ThePlan(unittest.TestCase):
    def test_it_reports_what_it_would_scan_and_scans_nothing(self):
        code, out, _ = run(
            "plan", f"--path={FIXTURES / 'basic'}", "--allowlist-file=.domain-allowlist",
            "--dry-run=true",
        )
        self.assertEqual(code, 0)
        self.assertIn("allowlist: .domain-allowlist (3 entries)", out)
        self.assertIn("baseline: none (0 entries)", out)
        self.assertIn("built-in: reserved=true single-label=true private-ip=true", out)
        self.assertIn("dry run: the scan does not run", out)
        self.assertNotIn("dirty.php", out)


if __name__ == "__main__":
    unittest.main()
