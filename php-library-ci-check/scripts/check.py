"""Plans the PHP version matrix of a library CI run, or gates its job results.

Two modes, both pure (no network, no file write except the GitHub output and
summary files that the caller names):

plan  Validates the JSON lists of PHP versions and prints the lists that the
      matrix jobs read: php-versions, php-versions-highest and
      lowest-php-version. static-checks-php must be one of the versions of
      php-versions, otherwise no job would run the static checks.

gate  Reads one "<job>:<result>:<enabled>" line per job. A job passes when its
      result is success, or skipped while it is not enabled. A skipped job
      that is enabled, and any failure, cancellation or unknown result, fails.

Exit status: 0 on success, 1 on a finding or an invalid input.

Standard library only. Run: python3 -I check.py --help
"""

import argparse
import json
import re
import sys

VERSION_RE = re.compile(r"[0-9]+\.[0-9]+")
JOB_RE = re.compile(r"^[a-z][a-z0-9-]*$")
RESULTS = ("success", "failure", "cancelled", "skipped")


class CheckError(Exception):
    """A problem in the inputs."""


def annotate(level, message):
    print(f"::{level}::{message}")


def version_key(version):
    return tuple(int(part) for part in version.split("."))


def parse_versions(name, raw):
    try:
        items = json.loads(raw)
    except ValueError:
        items = None
    valid = (
        isinstance(items, list)
        and items
        and all(isinstance(item, str) and VERSION_RE.fullmatch(item) for item in items)
    )
    if not valid or len(set(items)) != len(items):
        raise CheckError(f'{name} must be a JSON array of distinct PHP versions such as ["8.3","8.4"]')
    return items


def plan(php_versions, php_versions_highest, static_checks_php):
    """Returns the outputs of the plan mode, as an ordered dict of strings."""
    checks = parse_versions("php-versions", php_versions)
    highest = parse_versions("php-versions-highest", php_versions_highest) if php_versions_highest else checks
    if static_checks_php not in checks:
        raise CheckError(
            "static-checks-php must be one of the PHP versions of the checks job: no job would run the static checks"
        )
    return {
        "php-versions": json.dumps(checks, separators=(",", ":")),
        "php-versions-highest": json.dumps(highest, separators=(",", ":")),
        "lowest-php-version": min(checks, key=version_key),
    }


def parse_jobs(raw):
    jobs = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(":")
        if len(parts) != 3 or not JOB_RE.match(parts[0]):
            raise CheckError(f"jobs line {line!r} must be <job>:<result>:<enabled>")
        name, result, enabled = parts
        if result not in RESULTS:
            raise CheckError(f"jobs line {line!r}: result must be one of {', '.join(RESULTS)}")
        if enabled not in ("true", "false"):
            raise CheckError(f"jobs line {line!r}: enabled must be true or false")
        jobs.append((name, result, enabled == "true"))
    if not jobs:
        raise CheckError("jobs must list at least one job")
    names = [job[0] for job in jobs]
    if len(set(names)) != len(names):
        raise CheckError("jobs lists a job twice")
    return jobs


def gate(raw):
    """Returns (ok, report lines) for the jobs input."""
    ok, report = True, []
    for name, result, enabled in parse_jobs(raw):
        if result == "success":
            report.append(f"{name}: success")
        elif result == "skipped" and not enabled:
            report.append(f"{name}: skipped (disabled)")
        elif result == "skipped":
            ok = False
            annotate("error", f"job {name} was skipped although it is enabled")
            report.append(f"{name}: skipped although enabled")
        else:
            ok = False
            annotate("error", f"job {name} did not succeed: {result}")
            report.append(f"{name}: {result}")
    return ok, report


def append(path, text):
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


def run(args):
    if args.mode == "plan":
        outputs = plan(args.php_versions, args.php_versions_highest, args.static_checks_php)
        append(args.github_output, "".join(f"{key}={value}\n" for key, value in outputs.items()))
        for key, value in outputs.items():
            print(f"{key}={value}")
        return 0
    ok, report = gate(args.jobs)
    for line in report:
        print(line)
    append(args.summary_file, "### Required jobs\n\n" + "".join(f"- {line}\n" for line in report))
    return 0 if ok else 1


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--mode", required=True, choices=("plan", "gate"))
    parser.add_argument("--php-versions", default="")
    parser.add_argument("--php-versions-highest", default="")
    parser.add_argument("--static-checks-php", default="")
    parser.add_argument("--jobs", default="")
    parser.add_argument("--github-output", default="")
    parser.add_argument("--summary-file", default="")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except CheckError as error:
        annotate("error", str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
