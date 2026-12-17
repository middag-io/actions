"""Line coverage of a PHP library, measured once with PCOV, against a floor.

Two subcommands, both called by action.yml:

  plan  validates the coverage and coverage-floor inputs and prints what the
        check would do. Writes nothing and runs no tool, so a dry run can
        call it.
  run   runs the library's PHPUnit once with --coverage-clover, reads the
        line coverage of the Clover report, writes the percentage to the job
        summary and to the step outputs, and fails when it is below the
        floor.

The gate fails closed. A run that measures nothing fails: a missing PHPUnit
binary, a report that was not written, a report without a line metric, and a
report whose statement count is zero all fail, because none of them proves
that the library is covered. A floor of 0 only reports: the percentage is
published and the step passes whatever it is, so a library can adopt the job
before it declares its floor.

The suite runs through the library's own PHPUnit binary
(vendor/bin/phpunit) with PHPUnit's own configuration discovery
(phpunit.xml, then phpunit.xml.dist). A library whose suite needs more than
one configuration file measures only the default one here; that is one run,
by design, and its floor is the value of that run.

PCOV is the coverage driver: action.yml sets up PHP with coverage pcov for
this job, so PHPUnit finds a driver without Xdebug. The library needs a
<source> section in its PHPUnit configuration for PHPUnit to measure
anything; without it PHPUnit writes an empty report and the check fails.

The Clover report is parsed with a DOCTYPE and entity guard, like the other
XML this component reads: a report that declares either is refused instead
of expanded.

Standard library only. Run as ``python3 -I``.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence
from xml.etree import ElementTree
from xml.parsers import expat

# Written by PHPUnit under the work directory, never inside the library.
CLOVER_NAME = "clover.xml"
# The PHPUnit binary of the library, relative to its directory.
PHPUNIT_BINARY = Path("vendor") / "bin" / "phpunit"
# Percentages are reported with this many decimals, and the comparison with
# the floor uses the same rounded value, so the summary and the verdict agree.
DECIMALS = 2


class CoverageError(Exception):
    """A finding that stops the check; the message names the input or the cause."""


@dataclass(frozen=True)
class Options:
    enabled: bool
    floor: float


@dataclass(frozen=True)
class Measurement:
    """The line metric of a Clover report."""

    statements: int
    covered: int

    @property
    def percent(self) -> float:
        return round(self.covered * 100 / self.statements, DECIMALS)


def parse_bool(name: str, value: str) -> bool:
    if value not in ("true", "false"):
        raise CoverageError(f"input {name} must be true or false, got {value!r}")
    return value == "true"


def parse_floor(value: str) -> float:
    """The floor as a percentage from 0 to 100; empty means 0 (report only)."""
    text = value.strip()
    if text == "":
        return 0.0
    try:
        floor = float(text)
    except ValueError:
        raise CoverageError(f"input coverage-floor must be a number from 0 to 100, got {value!r}") from None
    if floor != floor or floor in (float("inf"), float("-inf")):
        raise CoverageError(f"input coverage-floor must be a number from 0 to 100, got {value!r}")
    if not 0 <= floor <= 100:
        raise CoverageError(f"input coverage-floor must be a number from 0 to 100, got {value!r}")
    return round(floor, DECIMALS)


def parse_options(coverage: str, floor: str) -> Options:
    """Validates the inputs; coverage-floor needs coverage true."""
    enabled = parse_bool("coverage", coverage)
    parsed_floor = parse_floor(floor)
    if not enabled and parsed_floor != 0:
        raise CoverageError("coverage-floor needs coverage true")
    return Options(enabled=enabled, floor=parsed_floor)


def format_percent(value: float) -> str:
    """A percentage without trailing zeros, so 90.0 prints as 90 and 87.5 as 87.5."""
    text = f"{value:.{DECIMALS}f}".rstrip("0").rstrip(".")
    return text or "0"


def command_plan(args: argparse.Namespace) -> int:
    options = parse_options(args.coverage, args.floor)
    if not options.enabled:
        print("Line coverage: off.")
        return 0
    verb = "Would" if args.dry_run == "true" else "Will"
    gate = (
        "report only (floor 0)"
        if options.floor == 0
        else f"fail below {format_percent(options.floor)}%"
    )
    print(
        f"{verb} run {PHPUNIT_BINARY} once with PCOV and --coverage-clover, "
        f"read the line coverage and {gate}."
    )
    return 0


def refuse_declaration(*_: object) -> None:
    raise CoverageError("declares a DOCTYPE or an entity, which the check does not accept")


def parse_clover(path: Path) -> ElementTree.Element:
    """Parses a Clover report, refusing a DOCTYPE and any entity declaration."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise CoverageError(f"the coverage report was not written ({error})") from None
    guard = expat.ParserCreate()
    guard.StartDoctypeDeclHandler = refuse_declaration
    guard.EntityDeclHandler = refuse_declaration
    guard.UnparsedEntityDeclHandler = refuse_declaration
    guard.ExternalEntityRefHandler = refuse_declaration
    try:
        guard.Parse(data, True)
        root = ElementTree.fromstring(data)
    except CoverageError as error:
        raise CoverageError(f"the coverage report {error}") from None
    except (expat.ExpatError, ElementTree.ParseError) as error:
        raise CoverageError(f"the coverage report is not well-formed XML: {error}") from None
    if root.tag != "coverage":
        raise CoverageError(f"the coverage report is not a Clover report (root element {root.tag})")
    return root


def metric_counts(element: ElementTree.Element) -> tuple[int, int] | None:
    """The statements and coveredstatements of a <metrics> element, when it has both."""
    statements = element.get("statements")
    covered = element.get("coveredstatements")
    if statements is None or covered is None:
        return None
    try:
        return int(statements), int(covered)
    except ValueError:
        raise CoverageError(
            f"the coverage report has a non-numeric line metric (statements={statements!r}, "
            f"coveredstatements={covered!r})"
        ) from None


def read_measurement(root: ElementTree.Element) -> Measurement:
    """The line metric of the report: the project total, else the sum of the files.

    PHPUnit writes a <metrics> element under <project> with the totals of the
    run. A report without it is summed file by file, so that a Clover report
    written by another tool is still read. A report with neither fails: the
    check cannot tell that anything was measured.
    """
    for project in root.findall("project"):
        for metrics in project.findall("metrics"):
            counts = metric_counts(metrics)
            if counts is not None:
                return Measurement(statements=counts[0], covered=counts[1])
    statements = 0
    covered = 0
    seen = False
    for metrics in root.iter("metrics"):
        counts = metric_counts(metrics)
        if counts is None:
            continue
        seen = True
        statements += counts[0]
        covered += counts[1]
    if not seen:
        raise CoverageError("the coverage report has no line metric (statements and coveredstatements)")
    return Measurement(statements=statements, covered=covered)


def escape_data(value: str) -> str:
    """The message of a workflow command: "%" and line breaks escaped, so that it stays one command."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def write_outputs(path: str, values: Mapping[str, str]) -> None:
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def append_summary(path: str, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def render_report(measurement: Measurement, floor: float, result: str) -> str:
    percent = format_percent(measurement.percent)
    if floor == 0:
        verdict = "No floor declared (coverage-floor 0): the percentage is reported only."
    elif result == "pass":
        verdict = f"At or above the floor of {format_percent(floor)}%."
    else:
        verdict = f"**Below the floor of {format_percent(floor)}%.**"
    return (
        "## Line coverage\n\n"
        f"- Lines covered: {measurement.covered} of {measurement.statements}\n"
        f"- Coverage: {percent}%\n"
        f"- {verdict}\n"
    )


def run_phpunit(command: Sequence[str], cwd: Path) -> int:
    print(f"::group::{' '.join(command)}", flush=True)
    result = subprocess.run(list(command), cwd=cwd, check=False)
    print("::endgroup::", flush=True)
    return result.returncode


def command_run(args: argparse.Namespace, runner: Callable = run_phpunit) -> int:
    options = parse_options(args.coverage, args.floor)
    if not options.enabled:
        return 0
    library = Path(args.library_dir).resolve()
    work = Path(args.work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    report = work / CLOVER_NAME
    try:
        binary = library / PHPUNIT_BINARY
        if not binary.is_file():
            raise CoverageError(
                f"{PHPUNIT_BINARY} was not found in the library: the coverage job needs PHPUnit "
                "among its development dependencies"
            )
        status = runner([str(binary), f"--coverage-clover={report}"], library)
        if status != 0:
            raise CoverageError(f"PHPUnit failed with exit code {status}")
        measurement = read_measurement(parse_clover(report))
        if measurement.statements == 0:
            raise CoverageError(
                "the coverage report measured no line: add a <source> section to the PHPUnit "
                "configuration of the library"
            )
    except CoverageError as error:
        message = f"The line coverage could not be measured: {error}"
        append_summary(args.summary_file, f"## Line coverage\n\n{message}\n")
        write_outputs(args.github_output, {"coverage-result": "error"})
        print(f"::error::{escape_data(message)}", flush=True)
        return 1
    percent = measurement.percent
    result = "fail" if options.floor > 0 and percent < options.floor else "pass"
    append_summary(args.summary_file, render_report(measurement, options.floor, result))
    write_outputs(
        args.github_output,
        {
            "coverage-result": result,
            "coverage-percent": format_percent(percent),
            "coverage-floor": format_percent(options.floor),
            "coverage-covered": str(measurement.covered),
            "coverage-statements": str(measurement.statements),
        },
    )
    if result == "fail":
        message = (
            f"line coverage {format_percent(percent)}% is below the floor of "
            f"{format_percent(options.floor)}%"
        )
        print(f"::error::{escape_data(message)}", flush=True)
        return 1
    print(
        f"Line coverage: {format_percent(percent)}% "
        f"({measurement.covered} of {measurement.statements} lines).",
        flush=True,
    )
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    run = sub.add_parser("run")
    for command in (plan, run):
        command.add_argument("--coverage", default="false")
        command.add_argument("--floor", default="0")
    plan.add_argument("--dry-run", default="false")
    plan.set_defaults(handler=command_plan)
    run.add_argument("--library-dir", required=True)
    run.add_argument("--work-dir", required=True)
    run.add_argument("--summary-file", default="")
    run.add_argument("--github-output", default="")
    run.set_defaults(handler=command_run)
    return root


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.handler(args)
    except CoverageError as error:
        print(f"::error::{escape_data(str(error))}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
