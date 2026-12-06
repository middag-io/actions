"""Tests of scripts/taint.py: the input, the configuration, the SARIF report and the run.

Psalm is never run here: the run tests replace the download and the Psalm
process, and read a SARIF report recorded from Psalm on the red fixture
fixtures/taint-flow (fixtures/recorded). The real run on that fixture is the
dry-run-php-library-check-red-taint job of the CI.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import taint  # noqa: E402

FIXTURES = HERE / "fixtures"
RECORDED_SARIF = (FIXTURES / "recorded" / "psalm-taint-flow.sarif").read_text(encoding="utf-8")
# Recorded the same way, with a psalm.xml that sets TaintedHtml to
# errorLevel="info": Psalm writes that flow as a SARIF "note".
RECORDED_INFO_SARIF = (FIXTURES / "recorded" / "psalm-taint-flow-info-level.sarif").read_text(encoding="utf-8")
# A library configuration that sets both flows of fixtures/taint-flow to
# errorLevel="info" and reportInfo="false". Recorded with Psalm on that
# fixture and that configuration: as is, Psalm drops both flows
# (report-info-false, no result at all); with the copy that the check runs
# (reportInfo="true"), both flows are SARIF notes (report-info-forced).
REPORT_INFO_FALSE_CONFIG = (FIXTURES / "recorded" / "psalm-report-info-false.xml").read_text(encoding="utf-8")
RECORDED_REPORT_INFO_FALSE_SARIF = (FIXTURES / "recorded" / "psalm-taint-flow-report-info-false.sarif").read_text(encoding="utf-8")
RECORDED_REPORT_INFO_FORCED_SARIF = (FIXTURES / "recorded" / "psalm-taint-flow-report-info-forced.sarif").read_text(encoding="utf-8")
PHAR = b"fake psalm phar"
CLEAN_SARIF = json.dumps({"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "Psalm"}}, "results": [
    {"ruleId": "UndefinedFunction", "level": "error", "message": {"text": "Function f does not exist"},
     "locations": [{"physicalLocation": {"artifactLocation": {"uri": "src/A.php"}, "region": {"startLine": 3}}}]},
    {"ruleId": "MissingReturnType", "level": "note", "message": {"text": "a note of another issue is not listed"}},
]}]})


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_of(data):
    calls = []

    def opener(url, timeout):
        calls.append(url)
        return FakeResponse(data)

    opener.calls = calls
    return opener


def outputs(work):
    path = work / "output"
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())


class PlanTest(unittest.TestCase):
    def plan(self, value, dry_run="true"):
        out = io.StringIO()
        with redirect_stdout(out):
            status = taint.main(["plan", f"--taint={value}", f"--dry-run={dry_run}"])
        return status, out.getvalue()

    def test_off_by_default(self):
        self.assertEqual(self.plan("false"), (0, "Taint analysis: off.\n"))

    def test_on_names_the_pinned_tool(self):
        status, text = self.plan("true", dry_run="false")
        self.assertEqual(status, 0)
        self.assertIn(f"Will run Psalm {taint.PSALM_VERSION}", text)
        self.assertIn("--taint-analysis", text)

    def test_the_input_must_be_true_or_false(self):
        status, text = self.plan("yes")
        self.assertEqual(status, 1)
        self.assertIn("::error::input taint must be true or false", text)


class PinTest(unittest.TestCase):
    def test_the_pinned_release_is_exact(self):
        self.assertRegex(taint.PSALM_VERSION, r"^\d+\.\d+\.\d+$")
        self.assertRegex(taint.PSALM_SHA256, r"^[0-9a-f]{64}$")
        self.assertEqual(taint.PSALM_URL, f"https://github.com/vimeo/psalm/releases/download/{taint.PSALM_VERSION}/psalm.phar")

    def test_the_checksum_is_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "psalm.phar"
            with self.assertRaisesRegex(taint.TaintError, "has SHA-256"):
                taint.download("https://example.invalid/psalm.phar", target, "0" * 64, opener_of(b"x"))
            self.assertFalse(target.exists())


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.library = self.tmp / "lib"
        shutil.copytree(FIXTURES / "taint-flow", self.library)

    def test_the_generated_configuration_lists_the_autoload_directories(self):
        config = taint.write_config(self.library)
        text = config.read_text(encoding="utf-8")
        self.assertIn('<directory name="src"/>', text)
        self.assertIn('<ignoreFiles><directory name="vendor"/></ignoreFiles>', text)

    def test_the_configuration_of_the_library_wins(self):
        (self.library / "psalm.xml.dist").write_text("<psalm/>", encoding="utf-8")
        self.assertIsNone(taint.write_config(self.library))

    def config_of(self, text, name="psalm.xml"):
        (self.library / name).write_text(text, encoding="utf-8")
        return taint.write_config(self.library)

    def test_report_info_false_runs_with_a_copy_that_reports_info(self):
        config = self.config_of(REPORT_INFO_FALSE_CONFIG)
        self.assertEqual(config, self.library / taint.GENERATED_CONFIG)
        root = ElementTree.parse(config).getroot()
        self.assertEqual(root.tag, "{https://getpsalm.org/schema/config}psalm")
        self.assertEqual(root.get("reportInfo"), "true")
        self.assertEqual(root.get("errorLevel"), "8")
        handlers = root.find("{https://getpsalm.org/schema/config}issueHandlers")
        self.assertEqual([(child.tag.split("}")[1], child.get("errorLevel")) for child in handlers],
                         [("TaintedHtml", "info"), ("TaintedTextWithQuotes", "info")])
        text = config.read_text(encoding="utf-8")
        self.assertIn('<psalm xmlns="https://getpsalm.org/schema/config"', text)
        self.assertNotIn("ns0:", text)
        self.assertEqual((self.library / "psalm.xml").read_text(encoding="utf-8"), REPORT_INFO_FALSE_CONFIG)

    def test_every_value_that_psalm_reads_as_false_is_turned_on(self):
        for value in ("false", "0", "no", " true", "TRUE", ""):
            with self.subTest(value=value):
                config = self.config_of(f'<psalm reportInfo="{value}"><projectFiles/></psalm>')
                self.assertEqual(ElementTree.parse(config).getroot().get("reportInfo"), "true")
                config.unlink()

    def test_a_configuration_that_reports_info_is_used_as_is(self):
        for text in ('<psalm reportInfo="true"/>', '<psalm reportInfo="1"/>', '<psalm errorLevel="1"/>',
                     '<psalm xmlns="https://getpsalm.org/schema/config"/>'):
            with self.subTest(text=text):
                self.assertIsNone(self.config_of(text))
                self.assertFalse((self.library / taint.GENERATED_CONFIG).exists())

    def test_psalm_xml_wins_over_psalm_xml_dist(self):
        (self.library / "psalm.xml.dist").write_text('<psalm reportInfo="true"/>', encoding="utf-8")
        config = self.config_of('<psalm reportInfo="false"/>')
        self.assertEqual(ElementTree.parse(config).getroot().get("reportInfo"), "true")

    def test_the_dist_configuration_is_checked_too(self):
        config = self.config_of('<psalm reportInfo="false"/>', name="psalm.xml.dist")
        self.assertEqual(ElementTree.parse(config).getroot().get("reportInfo"), "true")

    def test_the_configurations_are_read_in_the_order_of_psalm(self):
        self.assertEqual(taint.LIBRARY_CONFIGS, ("psalm.xml", "psalm.xml.dist", "psalm.dist.xml"))
        (self.library / "psalm.dist.xml").write_text('<psalm reportInfo="false"/>', encoding="utf-8")
        self.assertIsNone(self.config_of('<psalm reportInfo="true"/>', name="psalm.xml.dist"))

    def test_psalm_dist_xml_is_checked_too(self):
        config = self.config_of('<psalm reportInfo="false"/>', name="psalm.dist.xml")
        self.assertEqual(ElementTree.parse(config).getroot().get("reportInfo"), "true")
        config.unlink()
        self.assertIsNone(self.config_of('<psalm reportInfo="true"/>', name="psalm.dist.xml"))
        with self.assertRaisesRegex(taint.TaintError, "psalm.dist.xml of the library declares a DOCTYPE or an entity"):
            self.config_of('<!DOCTYPE psalm [<!ENTITY t "true">]><psalm reportInfo="&t;"/>', name="psalm.dist.xml")
        self.assertFalse((self.library / taint.GENERATED_CONFIG).exists())

    def test_a_doctype_or_an_entity_is_refused(self):
        for text in (
            '<!DOCTYPE psalm><psalm reportInfo="false"/>',
            '<!DOCTYPE psalm [<!ENTITY t "true">]><psalm reportInfo="&t;"/>',
            '<!DOCTYPE psalm [<!ENTITY x SYSTEM "file:///etc/passwd">]><psalm>&x;</psalm>',
            '<?xml version="1.0"?>\n<!DOCTYPE psalm SYSTEM "http://example.invalid/psalm.dtd"><psalm/>',
        ):
            with self.subTest(text=text):
                with self.assertRaisesRegex(taint.TaintError, "psalm.xml of the library declares a DOCTYPE or an entity"):
                    self.config_of(text)
                self.assertFalse((self.library / taint.GENERATED_CONFIG).exists())

    def test_a_configuration_that_is_not_psalm_xml_is_refused(self):
        with self.assertRaisesRegex(taint.TaintError, "not well-formed XML"):
            self.config_of('<psalm reportInfo="false">')
        with self.assertRaisesRegex(taint.TaintError, "not a Psalm configuration"):
            self.config_of('<phpunit reportInfo="false"/>')

    def test_the_command_runs_the_taint_analysis_with_a_sarif_report(self):
        command = taint.psalm_command(Path("/t/psalm.phar"), Path("/l/.cfg.xml"), Path("/r/out.sarif"))
        self.assertEqual(command, ["php", "/t/psalm.phar", "--config=.cfg.xml", "--taint-analysis", "--ignore-baseline",
                                   "--no-cache", "--no-progress", "--report=/r/out.sarif"])
        self.assertNotIn("--config", " ".join(taint.psalm_command(Path("p"), None, Path("s"))))

    def test_the_baseline_of_the_library_never_hides_a_flow(self):
        for config in (Path("/l/.cfg.xml"), None):
            with self.subTest(config=config):
                self.assertIn("--ignore-baseline", taint.psalm_command(Path("p"), config, Path("s")))


class FixtureLockTest(unittest.TestCase):
    def test_the_red_fixture_has_a_lock_without_packages(self):
        composer = json.loads((FIXTURES / "taint-flow" / "composer.json").read_text(encoding="utf-8"))
        lock = json.loads((FIXTURES / "taint-flow" / "composer.lock").read_text(encoding="utf-8"))
        self.assertRegex(lock["content-hash"], r"^[0-9a-f]{32}$")
        self.assertEqual((lock["packages"], lock["packages-dev"]), ([], []))
        self.assertEqual(lock["platform"], {"php": composer["require"]["php"]})


class SarifTest(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.sarif"
            path.write_text(text, encoding="utf-8")
            return taint.read_sarif(path)

    def test_the_recorded_report_holds_the_taint_flows(self):
        issues = self.read(RECORDED_SARIF)
        flows = [issue for issue in issues if issue.is_taint]
        self.assertEqual({issue.rule for issue in flows}, {"TaintedHtml", "TaintedTextWithQuotes"})
        self.assertTrue(all(issue.path == "src/Greeter.php" and issue.line == 16 for issue in flows))

    def test_a_flow_set_to_info_level_is_still_a_flow(self):
        issues = self.read(RECORDED_INFO_SARIF)
        self.assertEqual(sorted(issue.rule for issue in issues if issue.is_taint), ["TaintedHtml", "TaintedTextWithQuotes"])
        self.assertNotIn("PossiblyInvalidOperand", [issue.rule for issue in issues])

    def test_report_info_false_drops_the_flows_from_the_report(self):
        # Why the check turns reportInfo back on: the report Psalm writes with
        # the library's configuration as is holds no flow at all.
        self.assertEqual(self.read(RECORDED_REPORT_INFO_FALSE_SARIF), [])

    def test_the_forced_copy_reports_the_flows(self):
        issues = self.read(RECORDED_REPORT_INFO_FORCED_SARIF)
        self.assertEqual(sorted(issue.rule for issue in issues if issue.is_taint), ["TaintedHtml", "TaintedTextWithQuotes"])
        levels = {result["ruleId"]: result["level"] for result in json.loads(RECORDED_REPORT_INFO_FORCED_SARIF)["runs"][0]["results"]}
        self.assertEqual(levels["TaintedHtml"], "note")

    def test_a_flow_without_a_level_is_a_flow(self):
        issues = self.read(json.dumps({"runs": [{"results": [{"ruleId": "TaintedSql", "level": "none"}, {"ruleId": "TaintedShell"}]}]}))
        self.assertEqual([issue.rule for issue in issues], ["TaintedSql", "TaintedShell"])

    def test_other_issues_and_notes_are_not_flows(self):
        issues = self.read(CLEAN_SARIF)
        self.assertEqual([issue.rule for issue in issues], ["UndefinedFunction"])
        self.assertFalse(issues[0].is_taint)

    def test_an_unreadable_report_fails(self):
        with self.assertRaisesRegex(taint.TaintError, "not readable"):
            self.read("{")
        with self.assertRaisesRegex(taint.TaintError, "no runs"):
            self.read("{}")

    def test_an_empty_runs_array_fails(self):
        with self.assertRaisesRegex(taint.TaintError, "no runs"):
            self.read('{"version": "2.1.0", "runs": []}')


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.library = self.tmp / "lib"
        shutil.copytree(FIXTURES / "taint-flow", self.library)
        self.commands = []
        self.opener = opener_of(PHAR)
        patcher = mock.patch.object(taint, "PSALM_SHA256", hashlib.sha256(PHAR).hexdigest())
        patcher.start()
        self.addCleanup(patcher.stop)

    def runner(self, sarif=RECORDED_SARIF, status=2):
        def run(command, cwd):
            self.commands.append((command, cwd))
            self.assertTrue((Path(cwd) / taint.GENERATED_CONFIG).is_file())
            if sarif is not None:
                target = next(item.split("=", 1)[1] for item in command if item.startswith("--report="))
                Path(target).write_text(sarif, encoding="utf-8")
            return status
        return run

    def run_check(self, runner, value="true"):
        args = argparse.Namespace(
            taint=value, library_dir=str(self.library), library_path="libs/example", work_dir=str(self.tmp / "work"),
            artifact_name="php-library-check-taint", summary_file=str(self.tmp / "summary.md"),
            github_output=str(self.tmp / "output"),
        )
        out = io.StringIO()
        with redirect_stdout(out):
            status = taint.command_run(args, self.opener, runner)
        return status, out.getvalue()

    def test_the_red_fixture_fails_with_an_annotation_per_flow(self):
        status, text = self.run_check(self.runner())
        self.assertEqual(status, 1)
        self.assertIn("::error file=libs/example/src/Greeter.php,line=16::TaintedHtml: Detected tainted HTML", text)
        self.assertIn("::error::Taint analysis found 2 taint flow(s)", text)
        values = outputs(self.tmp)
        self.assertEqual(values["taint-result"], "fail")
        self.assertEqual(values["taint-flows"], "2")
        self.assertEqual(values["taint-report"], str((self.tmp / "work" / "report").resolve()))
        summary = (self.tmp / "summary.md").read_text(encoding="utf-8")
        self.assertIn("| TaintedHtml | `src/Greeter.php:16` | Detected tainted HTML |", summary)
        self.assertFalse((self.library / taint.GENERATED_CONFIG).exists())
        self.assertEqual(self.opener.calls, [taint.PSALM_URL])
        # The summary, from the messages of Psalm, is echoed with the
        # workflow commands stopped; the annotations come after the pause.
        token = re.search(r"^::stop-commands::([0-9a-f]{32})$", text, re.M).group(1)
        start, end = text.index(f"::stop-commands::{token}"), text.index(f"\n::{token}::\n")
        self.assertIn("## Taint analysis (Psalm)", text[start:end])
        self.assertGreater(text.index("::error file="), end)

    def test_a_flow_message_cannot_inject_a_workflow_command(self):
        sarif = json.dumps({"runs": [{"results": [{"ruleId": "TaintedSql", "level": "error",
                                                   "message": {"text": "x\n::add-mask::y\r\n::error::z 5%"}}]}]})
        status, text = self.run_check(self.runner(sarif=sarif))
        self.assertEqual(status, 1)
        self.assertIn("::error file=libs/example,line=0::TaintedSql: x%0A::add-mask::y%0D%0A::error::z 5%25", text)
        # Outside the pause, no line of the output comes from the message.
        token = re.search(r"^::stop-commands::([0-9a-f]{32})$", text, re.M).group(1)
        outside = text[:text.index(f"::stop-commands::{token}")] + text[text.index(f"\n::{token}::\n"):]
        self.assertNotIn("\n::add-mask::", outside)
        self.assertNotIn("\n::error::z", outside)

    def test_a_flow_at_info_level_fails(self):
        status, text = self.run_check(self.runner(sarif=RECORDED_INFO_SARIF))
        self.assertEqual(status, 1)
        self.assertIn("::error file=libs/example/src/Greeter.php,line=16::TaintedHtml: Detected tainted HTML", text)
        self.assertEqual(outputs(self.tmp)["taint-flows"], "2")

    def test_report_info_false_in_the_library_configuration_still_fails(self):
        (self.library / "psalm.xml").write_text(REPORT_INFO_FALSE_CONFIG, encoding="utf-8")
        seen = []

        def run(command, cwd):
            seen.append(ElementTree.parse(Path(cwd) / taint.GENERATED_CONFIG).getroot().get("reportInfo"))
            return self.runner(sarif=RECORDED_REPORT_INFO_FORCED_SARIF)(command, cwd)

        status, text = self.run_check(run)
        self.assertEqual(status, 1)
        self.assertEqual(seen, ["true"])
        self.assertIn(f"--config={taint.GENERATED_CONFIG}", self.commands[0][0])
        self.assertIn("::error::Taint analysis found 2 taint flow(s)", text)
        self.assertEqual(outputs(self.tmp)["taint-result"], "fail")
        self.assertFalse((self.library / taint.GENERATED_CONFIG).exists())
        self.assertEqual((self.library / "psalm.xml").read_text(encoding="utf-8"), REPORT_INFO_FALSE_CONFIG)

    def test_a_library_configuration_with_a_doctype_is_an_error(self):
        (self.library / "psalm.xml").write_text('<!DOCTYPE psalm [<!ENTITY t "true">]><psalm/>', encoding="utf-8")
        status, text = self.run_check(self.runner())
        self.assertEqual(status, 1)
        self.assertEqual(self.commands, [])
        self.assertIn("declares a DOCTYPE or an entity", text)
        self.assertEqual(outputs(self.tmp)["taint-result"], "error")

    def test_other_issues_do_not_fail(self):
        status, _ = self.run_check(self.runner(sarif=CLEAN_SARIF))
        self.assertEqual(status, 0)
        self.assertEqual(outputs(self.tmp)["taint-result"], "pass")
        self.assertEqual(outputs(self.tmp)["taint-flows"], "0")
        self.assertIn("1 other Psalm issue(s)", (self.tmp / "summary.md").read_text(encoding="utf-8"))

    def test_a_crash_of_psalm_fails(self):
        status, text = self.run_check(self.runner(status=255))
        self.assertEqual(status, 1)
        self.assertIn("Psalm failed with exit code 255", text)
        self.assertEqual(outputs(self.tmp)["taint-result"], "error")
        self.assertFalse((self.library / taint.GENERATED_CONFIG).exists())

    def test_an_empty_runs_array_is_an_error(self):
        for status in (0, 2):
            with self.subTest(status=status):
                (self.tmp / "output").unlink(missing_ok=True)
                status_code, text = self.run_check(self.runner(sarif='{"version": "2.1.0", "runs": []}', status=status))
                self.assertEqual(status_code, 1)
                self.assertIn("has no runs", text)
                self.assertEqual(outputs(self.tmp)["taint-result"], "error")

    def test_exit_code_2_without_an_issue_in_the_report_is_an_error(self):
        empty = json.dumps({"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "Psalm"}}, "results": []}]})
        status, text = self.run_check(self.runner(sarif=empty, status=2))
        self.assertEqual(status, 1)
        self.assertIn("Psalm exited with code 2 (issues found) but its SARIF report holds no issue", text)
        self.assertEqual(outputs(self.tmp)["taint-result"], "error")
        self.assertFalse((self.library / taint.GENERATED_CONFIG).exists())

    def test_exit_code_0_with_an_empty_report_passes(self):
        empty = json.dumps({"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "Psalm"}}, "results": []}]})
        status, _ = self.run_check(self.runner(sarif=empty, status=0))
        self.assertEqual(status, 0)
        self.assertEqual(outputs(self.tmp)["taint-result"], "pass")

    def test_no_report_fails(self):
        status, text = self.run_check(self.runner(sarif=None, status=0))
        self.assertEqual(status, 1)
        self.assertIn("wrote no SARIF report", text)

    def test_off_does_nothing(self):
        status, _ = self.run_check(self.runner(), value="false")
        self.assertEqual(status, 0)
        self.assertEqual(self.commands, [])
        self.assertEqual(outputs(self.tmp), {})


class WorkflowCommandTest(unittest.TestCase):
    def test_tool_text_is_printed_with_the_workflow_commands_stopped(self):
        texts = []
        for _ in range(2):
            out = io.StringIO()
            with redirect_stdout(out):
                taint.print_untrusted("line\n::error::injected\n::endgroup::")
            texts.append(out.getvalue())
        tokens = []
        for text in texts:
            lines = text.splitlines()
            match = re.fullmatch(r"::stop-commands::([0-9a-f]{32})", lines[0])
            self.assertIsNotNone(match, text)
            self.assertEqual(lines[1:4], ["line", "::error::injected", "::endgroup::"])
            self.assertEqual(lines[4], f"::{match.group(1)}::")
            tokens.append(match.group(1))
        self.assertNotEqual(tokens[0], tokens[1])

    def test_a_message_stays_one_command(self):
        self.assertEqual(taint.escape_data("a\r\n::error::b 100%"), "a%0D%0A::error::b 100%25")


if __name__ == "__main__":
    unittest.main()
