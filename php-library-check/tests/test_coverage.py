"""Unit tests of the line coverage check (scripts/coverage.py).

No PHP and no PHPUnit run here: the runner is a stub that writes the Clover
report the test wants, so every branch of the gate is reached, including the
ones that must fail closed.
"""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import coverage  # noqa: E402

CLOVER = """<?xml version="1.0" encoding="UTF-8"?>
<coverage generated="1">
  <project timestamp="1">
    <file name="/src/A.php">
      <metrics statements="{file_statements}" coveredstatements="{file_covered}"/>
    </file>
    <metrics statements="{statements}" coveredstatements="{covered}"/>
  </project>
</coverage>
"""

CLOVER_FILES_ONLY = """<?xml version="1.0" encoding="UTF-8"?>
<coverage generated="1">
  <project timestamp="1">
    <file name="/src/A.php">
      <metrics statements="6" coveredstatements="3"/>
    </file>
    <file name="/src/B.php">
      <metrics statements="4" coveredstatements="4"/>
    </file>
  </project>
</coverage>
"""

CLOVER_NO_METRIC = """<?xml version="1.0" encoding="UTF-8"?>
<coverage generated="1"><project timestamp="1"><file name="/src/A.php"/></project></coverage>
"""

CLOVER_DOCTYPE = """<?xml version="1.0"?>
<!DOCTYPE coverage [<!ENTITY x "y">]>
<coverage><project><metrics statements="10" coveredstatements="10"/></project></coverage>
"""


class Harness:
    """A library directory with a fake PHPUnit binary and a scripted runner."""

    def __init__(self, directory: str, clover: str | None, status: int = 0) -> None:
        self.library = Path(directory) / "library"
        (self.library / "vendor" / "bin").mkdir(parents=True)
        (self.library / coverage.PHPUNIT_BINARY).write_text("#!/bin/sh\n", encoding="utf-8")
        self.work = Path(directory) / "work"
        self.summary = Path(directory) / "summary.md"
        self.output = Path(directory) / "output.txt"
        self.clover = clover
        self.status = status
        self.commands: list[list[str]] = []

    def runner(self, command, cwd):  # noqa: ANN001
        self.commands.append(list(command))
        if self.clover is not None:
            report = command[-1].split("=", 1)[1]
            Path(report).parent.mkdir(parents=True, exist_ok=True)
            Path(report).write_text(self.clover, encoding="utf-8")
        return self.status

    def run(self, floor: str = "0", enabled: str = "true") -> int:
        args = coverage.parser().parse_args(
            [
                "run",
                f"--coverage={enabled}",
                f"--floor={floor}",
                f"--library-dir={self.library}",
                f"--work-dir={self.work}",
                f"--summary-file={self.summary}",
                f"--github-output={self.output}",
            ]
        )
        return coverage.command_run(args, runner=self.runner)

    def outputs(self) -> dict[str, str]:
        if not self.output.exists():
            return {}
        pairs = (line.split("=", 1) for line in self.output.read_text(encoding="utf-8").splitlines() if line)
        return {key: value for key, value in pairs}

    def summary_text(self) -> str:
        return self.summary.read_text(encoding="utf-8") if self.summary.exists() else ""


def clover(statements: int, covered: int) -> str:
    return CLOVER.format(
        statements=statements, covered=covered, file_statements=statements, file_covered=covered
    )


class ParseOptionsTest(unittest.TestCase):
    def test_coverage_must_be_a_boolean(self) -> None:
        with self.assertRaises(coverage.CoverageError):
            coverage.parse_options("yes", "0")

    def test_floor_must_be_a_number_in_range(self) -> None:
        for value in ("abc", "-1", "101", "nan", "inf"):
            with self.subTest(value=value), self.assertRaises(coverage.CoverageError):
                coverage.parse_options("true", value)

    def test_empty_floor_is_zero(self) -> None:
        self.assertEqual(coverage.parse_options("true", "").floor, 0.0)

    def test_floor_needs_coverage_true(self) -> None:
        with self.assertRaises(coverage.CoverageError):
            coverage.parse_options("false", "80")

    def test_floor_zero_without_coverage_is_accepted(self) -> None:
        self.assertFalse(coverage.parse_options("false", "0").enabled)

    def test_a_decimal_floor_is_kept(self) -> None:
        self.assertEqual(coverage.parse_options("true", "87.5").floor, 87.5)


class FormatPercentTest(unittest.TestCase):
    def test_trailing_zeros_are_dropped(self) -> None:
        self.assertEqual(coverage.format_percent(90.0), "90")
        self.assertEqual(coverage.format_percent(87.5), "87.5")
        self.assertEqual(coverage.format_percent(87.25), "87.25")
        self.assertEqual(coverage.format_percent(0.0), "0")


class PlanTest(unittest.TestCase):
    def plan(self, enabled: str, floor: str, dry_run: str = "true") -> str:
        args = coverage.parser().parse_args(
            ["plan", f"--coverage={enabled}", f"--floor={floor}", f"--dry-run={dry_run}"]
        )
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(coverage.command_plan(args), 0)
        return buffer.getvalue()

    def test_off(self) -> None:
        self.assertIn("off", self.plan("false", "0"))

    def test_floor_zero_reports_only(self) -> None:
        self.assertIn("report only", self.plan("true", "0"))

    def test_floor_is_printed(self) -> None:
        text = self.plan("true", "80", dry_run="false")
        self.assertIn("fail below 80%", text)
        self.assertIn("Will", text)


class ReadMeasurementTest(unittest.TestCase):
    def read(self, text: str) -> coverage.Measurement:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "clover.xml"
            path.write_text(text, encoding="utf-8")
            return coverage.read_measurement(coverage.parse_clover(path))

    def test_project_total_wins_over_the_files(self) -> None:
        text = CLOVER.format(statements=10, covered=5, file_statements=2, file_covered=1)
        self.assertEqual(self.read(text), coverage.Measurement(statements=10, covered=5))

    def test_files_are_summed_without_a_project_total(self) -> None:
        self.assertEqual(self.read(CLOVER_FILES_ONLY), coverage.Measurement(statements=10, covered=7))

    def test_a_report_without_a_line_metric_fails(self) -> None:
        with self.assertRaises(coverage.CoverageError):
            self.read(CLOVER_NO_METRIC)

    def test_a_doctype_is_refused(self) -> None:
        with self.assertRaises(coverage.CoverageError):
            self.read(CLOVER_DOCTYPE)

    def test_a_report_that_is_not_clover_fails(self) -> None:
        with self.assertRaises(coverage.CoverageError):
            self.read("<phpunit/>")

    def test_a_malformed_report_fails(self) -> None:
        with self.assertRaises(coverage.CoverageError):
            self.read("<coverage>")

    def test_a_non_numeric_metric_fails(self) -> None:
        text = """<coverage><project><metrics statements="x" coveredstatements="1"/></project></coverage>"""
        with self.assertRaises(coverage.CoverageError):
            self.read(text)

    def test_percent_is_rounded_to_two_decimals(self) -> None:
        self.assertEqual(coverage.Measurement(statements=3, covered=1).percent, 33.33)


class RunTest(unittest.TestCase):
    def test_off_runs_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(10, 10))
            self.assertEqual(harness.run(enabled="false"), 0)
            self.assertEqual(harness.commands, [])
            self.assertEqual(harness.outputs(), {})

    def test_above_the_floor_passes_and_publishes_the_percentage(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(10, 9))
            self.assertEqual(harness.run(floor="80"), 0)
            self.assertEqual(
                harness.outputs(),
                {
                    "coverage-result": "pass",
                    "coverage-percent": "90",
                    "coverage-floor": "80",
                    "coverage-covered": "9",
                    "coverage-statements": "10",
                },
            )
            self.assertIn("90%", harness.summary_text())

    def test_exactly_the_floor_passes(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(10, 8))
            self.assertEqual(harness.run(floor="80"), 0)
            self.assertEqual(harness.outputs()["coverage-result"], "pass")

    def test_below_the_floor_fails(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(10, 7))
            self.assertEqual(harness.run(floor="80"), 1)
            self.assertEqual(harness.outputs()["coverage-result"], "fail")
            self.assertEqual(harness.outputs()["coverage-percent"], "70")
            self.assertIn("Below the floor", harness.summary_text())

    def test_floor_zero_reports_and_passes(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(10, 1))
            self.assertEqual(harness.run(floor="0"), 0)
            self.assertEqual(harness.outputs()["coverage-result"], "pass")
            self.assertIn("No floor declared", harness.summary_text())

    def test_the_clover_report_is_written_outside_the_library(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(10, 10))
            harness.run()
            report = Path(harness.commands[0][-1].split("=", 1)[1])
            self.assertEqual(report.parent, harness.work.resolve())
            self.assertFalse(str(report).startswith(str(harness.library.resolve())))

    def test_a_failing_suite_fails_the_check(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(10, 10), status=1)
            self.assertEqual(harness.run(floor="0"), 1)
            self.assertEqual(harness.outputs()["coverage-result"], "error")

    def test_a_missing_report_fails_the_check(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, None)
            self.assertEqual(harness.run(floor="0"), 1)
            self.assertEqual(harness.outputs()["coverage-result"], "error")
            self.assertIn("could not be measured", harness.summary_text())

    def test_a_report_that_measured_nothing_fails_the_check(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(0, 0))
            self.assertEqual(harness.run(floor="0"), 1)
            self.assertEqual(harness.outputs()["coverage-result"], "error")
            self.assertIn("measured no line", harness.summary_text())

    def test_a_missing_phpunit_binary_fails_the_check(self) -> None:
        with TemporaryDirectory() as directory:
            harness = Harness(directory, clover(10, 10))
            (harness.library / coverage.PHPUNIT_BINARY).unlink()
            self.assertEqual(harness.run(floor="0"), 1)
            self.assertEqual(harness.commands, [])
            self.assertEqual(harness.outputs()["coverage-result"], "error")


class MainTest(unittest.TestCase):
    def test_a_bad_input_fails_with_an_annotation(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            status = coverage.main(["plan", "--coverage=maybe"])
        self.assertEqual(status, 1)
        self.assertIn("::error::", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
