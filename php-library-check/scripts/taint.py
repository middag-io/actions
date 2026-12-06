"""Taint analysis of a PHP library with Psalm.

Two subcommands, both called by action.yml:

  plan  validates the taint input and prints what the check would do. Writes
        nothing and runs no tool, so a dry run can call it.
  run   downloads the Psalm PHAR of PSALM_VERSION, checks its SHA-256, runs
        psalm --taint-analysis with a SARIF report, and fails when the report
        holds a taint flow (an issue whose rule starts with "Tainted":
        untrusted input that reaches SQL, HTML, a header, a file path, a
        shell, unserialize and the other Psalm sinks). Writes the SARIF file
        to a report directory for upload, a summary to the job summary, an
        error annotation per flow and the step outputs.

A taint flow counts at any SARIF level: a Tainted* issue set to
errorLevel="info" is a SARIF "note" and still fails. Psalm drops an
info-level issue entirely when the configuration sets reportInfo="false",
so the check never runs with that setting (see below). Only an explicit
opt-out in the library's configuration or code keeps a flow out of the
report: errorLevel="suppress", @psalm-suppress, or a file or directory
excluded from the analysis (projectFiles/ignoreFiles,
taintAnalysis/ignoreFiles). Other issues that Psalm prints in that mode
(types, undefined symbols), at the level error or warning, are listed in the
summary and do not fail the job: the type checks of a library are its own
static checks. A failure of Psalm itself (an exit status other than 0 and 2,
no readable SARIF report, a report with an empty runs array, or the exit
status 2 with no issue in the report) fails the job.

The library's own Psalm configuration (psalm.xml, psalm.xml.dist or
psalm.dist.xml, the first that exists, in the order of Psalm) is used
when it has one, without its error baseline (--ignore-baseline). It is
parsed first (a DOCTYPE or an entity declaration is refused); when its root
sets reportInfo to anything but true, Psalm runs with a temporary copy that
sets reportInfo="true", written next to the original so that its relative
paths resolve, and removed afterwards. Otherwise a temporary configuration
is written next to composer.json, with the autoload directories of
composer.json as project files, and removed afterwards.

Standard library only. Run as ``python3 -I``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Mapping, Sequence
from xml.etree import ElementTree
from xml.parsers import expat
from xml.sax.saxutils import quoteattr

# Psalm runs as a PHAR from its GitHub release, pinned by version and
# SHA-256. Update both together (the PHAR is signed by the Psalm signing key,
# psalm.phar.asc on the same release).
PSALM_VERSION = "7.29.0"
PSALM_SHA256 = "536b4ef04622e7438c678f4fb7931576232c07135015c04dc2571ff86d1e6cc4"
PSALM_URL = f"https://github.com/vimeo/psalm/releases/download/{PSALM_VERSION}/psalm.phar"
# In the order of Psalm (Config::DEFAULT_FILE_NAMES): the first that exists wins.
LIBRARY_CONFIGS = ("psalm.xml", "psalm.xml.dist", "psalm.dist.xml")
GENERATED_CONFIG = ".php-library-check-psalm.xml"
PSALM_NAMESPACE = "https://getpsalm.org/schema/config"
# Psalm reads a boolean attribute as true only when its text is exactly one of these.
PSALM_TRUE = ("true", "1")
TAINT_RULE_PREFIX = "Tainted"
# Exit status of Psalm: 0 no issue, 2 issues found; anything else is a failure of the tool.
PSALM_EXIT_OK = 0
PSALM_EXIT_ISSUES = 2
SUMMARY_FLOWS = 30
DOWNLOAD_ATTEMPTS = 3


class TaintError(Exception):
    """A finding that stops the check; the message names the input or the cause."""


def parse_bool(name: str, value: str) -> bool:
    if value not in ("true", "false"):
        raise TaintError(f"input {name} must be true or false, got {value!r}")
    return value == "true"


def command_plan(args: argparse.Namespace) -> int:
    if not parse_bool("taint", args.taint):
        print("Taint analysis: off.")
        return 0
    verb = "Would" if args.dry_run == "true" else "Will"
    print(f"{verb} run Psalm {PSALM_VERSION} (PHAR, SHA-256 checked) with --taint-analysis; a taint flow fails the job.")
    return 0


def download(url: str, target: Path, expected_sha256: str, opener: Callable = urllib.request.urlopen) -> Path:
    """Downloads url to target and checks its SHA-256; a mismatch writes nothing and fails."""
    last_error: Exception | None = None
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with opener(url, timeout=120) as response:
                data = response.read()
            break
        except OSError as error:
            last_error = error
            if attempt < DOWNLOAD_ATTEMPTS:
                time.sleep(2 * attempt)
    else:
        raise TaintError(f"downloading {url} failed: {last_error}")
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected_sha256:
        raise TaintError(f"{url} has SHA-256 {digest}, expected {expected_sha256}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def autoload_directories(library_dir: Path) -> list[str]:
    """The existing directories of the psr-4, psr-0 and classmap autoload of composer.json."""
    try:
        composer = json.loads((library_dir / "composer.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise TaintError(f"composer.json of the library is not readable JSON: {error}") from None
    autoload = composer.get("autoload") if isinstance(composer, dict) else None
    found: list[str] = []
    if isinstance(autoload, dict):
        values: list[object] = []
        for kind in ("psr-4", "psr-0"):
            mapping = autoload.get(kind)
            if isinstance(mapping, dict):
                values.extend(mapping.values())
        classmap = autoload.get("classmap")
        if isinstance(classmap, list):
            values.extend(classmap)
        for value in values:
            for item in value if isinstance(value, list) else [value]:
                if not isinstance(item, str):
                    continue
                name = item.strip().rstrip("/") or "."
                if (library_dir / name).is_dir() and name not in found:
                    found.append(name)
    if not found:
        raise TaintError("composer.json has no autoload directory: add a Psalm configuration to the library")
    return found


def refuse_declaration(*_: object) -> None:
    raise TaintError("declares a DOCTYPE or an entity, which the check does not accept")


def parse_library_config(path: Path) -> ElementTree.Element:
    """Parses a Psalm configuration of the library, refusing a DOCTYPE and any entity declaration."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise TaintError(f"{path.name} of the library is not readable: {error}") from None
    guard = expat.ParserCreate()
    guard.StartDoctypeDeclHandler = refuse_declaration
    guard.EntityDeclHandler = refuse_declaration
    guard.UnparsedEntityDeclHandler = refuse_declaration
    guard.ExternalEntityRefHandler = refuse_declaration
    try:
        guard.Parse(data, True)
        root = ElementTree.fromstring(data)
    except TaintError as error:
        raise TaintError(f"{path.name} of the library {error}") from None
    except (expat.ExpatError, ElementTree.ParseError) as error:
        raise TaintError(f"{path.name} of the library is not well-formed XML: {error}") from None
    if root.tag not in ("psalm", f"{{{PSALM_NAMESPACE}}}psalm"):
        raise TaintError(f"{path.name} of the library is not a Psalm configuration (root element {root.tag})")
    return root


def write_report_info_copy(library_dir: Path, source: Path) -> Path | None:
    """Writes a copy of the library's configuration with reportInfo="true", or returns None when it needs none.

    With reportInfo set to false, Psalm drops every issue at the level info
    (Config::getReportingLevel turns it into a suppression), so a Tainted*
    issue that the configuration sets to errorLevel="info" would never reach
    the report. The copy sits next to the original, so the relative paths of
    the configuration resolve the same way.
    """
    root = parse_library_config(source)
    value = root.get("reportInfo")
    if value is None or value in PSALM_TRUE:
        return None
    root.set("reportInfo", "true")
    if root.tag.startswith("{"):
        ElementTree.register_namespace("", PSALM_NAMESPACE)
    config = library_dir / GENERATED_CONFIG
    try:
        ElementTree.ElementTree(root).write(config, encoding="utf-8", xml_declaration=True)
    except (OSError, ValueError) as error:
        config.unlink(missing_ok=True)
        raise TaintError(f"the copy of {source.name} with reportInfo=\"true\" could not be written: {error}") from None
    return config


def write_config(library_dir: Path) -> Path | None:
    """Writes the temporary configuration Psalm runs with, or returns None when it runs with the library's own as is.

    The library's own configuration is the first of LIBRARY_CONFIGS that
    exists, in the order Psalm looks for it; it is copied only to turn
    reportInfo back on. Without one, a configuration is generated from the
    autoload directories of composer.json.
    """
    for name in LIBRARY_CONFIGS:
        if (library_dir / name).is_file():
            return write_report_info_copy(library_dir, library_dir / name)
    directories = "\n".join(f"        <directory name={quoteattr(name)}/>" for name in autoload_directories(library_dir))
    config = library_dir / GENERATED_CONFIG
    config.write_text(
        '<?xml version="1.0"?>\n'
        '<psalm errorLevel="8" resolveFromConfigFile="true" findUnusedCode="false" findUnusedBaselineEntry="false"'
        ' xmlns="https://getpsalm.org/schema/config">\n'
        "    <projectFiles>\n"
        f"{directories}\n"
        '        <ignoreFiles><directory name="vendor"/></ignoreFiles>\n'
        "    </projectFiles>\n"
        "</psalm>\n",
        encoding="utf-8",
    )
    return config


def psalm_command(phar: Path, config: Path | None, sarif: Path) -> list[str]:
    # --ignore-baseline: an errorBaseline of the library's configuration
    # would otherwise hide every taint flow that it lists.
    command = ["php", str(phar), "--taint-analysis", "--ignore-baseline", "--no-cache", "--no-progress", f"--report={sarif}"]
    if config is not None:
        command.insert(2, f"--config={config.name}")
    return command


@dataclass(frozen=True)
class Issue:
    rule: str
    path: str
    line: int
    message: str

    @property
    def is_taint(self) -> bool:
        return self.rule.startswith(TAINT_RULE_PREFIX)


def read_sarif(path: Path) -> list[Issue]:
    """The issues of a Psalm SARIF report: every taint flow, and the other issues at the level error or warning.

    A taint flow is kept at any level: a library configuration that sets a
    Tainted* issue to errorLevel="info" makes it a SARIF "note", and that must
    not hide the flow (write_config keeps reportInfo on, so Psalm writes the
    note). Only an explicit opt-out (errorLevel="suppress", @psalm-suppress,
    or a file excluded by projectFiles/ignoreFiles or
    taintAnalysis/ignoreFiles) keeps a flow out of the report.
    """
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise TaintError("Psalm wrote no SARIF report") from None
    except (OSError, json.JSONDecodeError) as error:
        raise TaintError(f"the SARIF report of Psalm is not readable: {error}") from None
    runs = report.get("runs") if isinstance(report, dict) else None
    if not isinstance(runs, list) or not runs:
        # An empty runs array is not a report of an analysis that ran.
        raise TaintError("the SARIF report of Psalm has no runs")
    issues: list[Issue] = []
    for run in runs:
        for result in (run.get("results") or []) if isinstance(run, dict) else []:
            if not isinstance(result, dict):
                continue
            rule = str(result.get("ruleId", ""))
            if not rule.startswith(TAINT_RULE_PREFIX) and result.get("level", "warning") not in ("error", "warning"):
                continue
            location: Mapping[str, object] = {}
            locations = result.get("locations")
            if isinstance(locations, list) and locations and isinstance(locations[0], dict):
                location = locations[0].get("physicalLocation") or {}
            artifact = location.get("artifactLocation") if isinstance(location, dict) else {}
            region = location.get("region") if isinstance(location, dict) else {}
            message = result.get("message")
            issues.append(Issue(
                rule=rule,
                path=str(artifact.get("uri", "")) if isinstance(artifact, dict) else "",
                line=int(region.get("startLine") or 0) if isinstance(region, dict) else 0,
                message=str(message.get("text", "")) if isinstance(message, dict) else "",
            ))
    return issues


def escape_annotation(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A").replace(":", "%3A").replace(",", "%2C")


def escape_data(value: str) -> str:
    """The message of a workflow command: "%" and line breaks escaped, so that it stays one command."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def print_untrusted(text: str) -> None:
    """Prints text derived from the output of a tool with the workflow commands stopped.

    No line of it can then run as a workflow command (an annotation, a mask,
    a group). The token is random for each call, so the text cannot end the
    pause itself.
    """
    token = secrets.token_hex(16)
    print(f"::stop-commands::{token}", flush=True)
    print(text, flush=True)
    print(f"::{token}::", flush=True)


def annotation_path(library_path: str, path: str) -> str:
    """The path of a file relative to the checkout, for an annotation."""
    base = PurePosixPath(library_path)
    return path if str(base) in ("", ".") else (base / path).as_posix()


def render_summary(issues: Sequence[Issue], artifact: str) -> str:
    flows = [issue for issue in issues if issue.is_taint]
    others = [issue for issue in issues if not issue.is_taint]
    lines = ["## Taint analysis (Psalm)", "", f"Psalm {PSALM_VERSION}, --taint-analysis. Taint flows: {len(flows)}.", ""]
    if not flows:
        lines.append("No taint flow.")
    else:
        lines += ["| Issue | Location | Message |", "| --- | --- | --- |"]
        for issue in flows[:SUMMARY_FLOWS]:
            lines.append(f"| {issue.rule} | `{issue.path}:{issue.line}` | {issue.message.replace('|', '/')} |")
        if len(flows) > SUMMARY_FLOWS:
            lines.append(f"| ... | {len(flows) - SUMMARY_FLOWS} more | |")
        lines += ["", f"The SARIF report, with the path of each flow, is in the artifact `{artifact}`."]
    if others:
        lines += ["", f"{len(others)} other Psalm issue(s) were reported and do not fail the job."]
    return "\n".join(lines) + "\n"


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


def run_psalm(command: Sequence[str], cwd: Path) -> int:
    print(f"::group::{' '.join(command)}", flush=True)
    result = subprocess.run(list(command), cwd=cwd, check=False)
    print("::endgroup::", flush=True)
    return result.returncode


def command_run(args: argparse.Namespace, opener: Callable = urllib.request.urlopen, runner: Callable = run_psalm) -> int:
    if not parse_bool("taint", args.taint):
        return 0
    library_dir = Path(args.library_dir)
    work = Path(args.work_dir).resolve()
    report_dir = work / "report"
    report_dir.mkdir(parents=True, exist_ok=True)
    sarif = report_dir / "psalm-taint.sarif"
    config: Path | None = None
    try:
        phar = download(PSALM_URL, work / "psalm.phar", PSALM_SHA256, opener)
        config = write_config(library_dir)
        status = runner(psalm_command(phar, config, sarif), library_dir)
        if status not in (PSALM_EXIT_OK, PSALM_EXIT_ISSUES):
            raise TaintError(f"Psalm failed with exit code {status}")
        issues = read_sarif(sarif)
        if status == PSALM_EXIT_ISSUES and not issues:
            # Psalm exits 2 only when it found an issue: a report without
            # one does not describe that run.
            raise TaintError(f"Psalm exited with code {status} (issues found) but its SARIF report holds no issue")
    except TaintError as error:
        message = f"The taint analysis could not run: {error}"
        append_summary(args.summary_file, f"## Taint analysis (Psalm)\n\n{message}\n")
        write_outputs(args.github_output, {"taint-result": "error", "taint-report": str(report_dir)})
        print(f"::error::{escape_data(message)}", flush=True)
        return 1
    finally:
        if config is not None:
            config.unlink(missing_ok=True)
    flows = [issue for issue in issues if issue.is_taint]
    summary = render_summary(issues, args.artifact_name)
    append_summary(args.summary_file, summary)
    write_outputs(args.github_output, {
        "taint-result": "fail" if flows else "pass", "taint-flows": str(len(flows)), "taint-report": str(report_dir),
    })
    print_untrusted(summary)
    for issue in flows:
        location = f"file={escape_annotation(annotation_path(args.library_path, issue.path))},line={issue.line}"
        print(f"::error {location}::{escape_data(f'{issue.rule}: {issue.message}')}", flush=True)
    if flows:
        print(f"::error::Taint analysis found {len(flows)} taint flow(s)", flush=True)
        return 1
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    run = sub.add_parser("run")
    for command in (plan, run):
        command.add_argument("--taint", default="false")
    plan.add_argument("--dry-run", default="false")
    run.add_argument("--library-dir", required=True)
    run.add_argument("--library-path", default=".")
    run.add_argument("--work-dir", required=True)
    run.add_argument("--artifact-name", default="")
    run.add_argument("--summary-file", default="")
    run.add_argument("--github-output", default="")
    return root


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return {"plan": command_plan, "run": command_run}[args.command](args)
    except TaintError as error:
        print(f"::error::{escape_data(str(error))}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
