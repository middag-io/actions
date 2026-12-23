"""Plans the PHP version matrix of a library CI run, detects a docs-only pull request, or gates its job results.

Four modes, all pure (no network, no file write except the GitHub output and
summary files that the caller names):

plan  Validates the JSON lists of PHP versions and prints the lists that the
      matrix jobs read: php-versions, php-versions-highest and
      lowest-php-version. static-checks-php must be one of the versions of
      php-versions, otherwise no job would run the static checks.

changes  Decides whether a pull request changes only documentation files:
      docs-only is true when the event is a pull_request, docs-only-paths is
      not empty, at least one file changed and every changed file matches one
      of the patterns. The files come from git diff --name-only --no-renames
      origin/<base-ref>...HEAD of the checkout (fetch-depth: 0). Anything
      else, a dry run included, gives false, which keeps every job on.

gate  Reads one "<job>:<result>:<enabled>" line per job. A job passes when its
      result is success, or skipped while it is not enabled. A skipped job
      that is enabled, and any failure, cancellation or unknown result, fails.
      An optional fourth field, tool-error, says that the check of the job did
      not finish: the result is the same, and the message says that it is not
      a finding. On a job that is not enabled it gives a warning.

red-fixture  Requires that a check step, run with continue-on-error on a
      fixture that must fail, failed with violations: step-outcome failure
      and a violation count of at least 1 (exactly expected-violations when
      that is not 0). A failure without a count (an input error) fails. In a
      dry run the step only validated its inputs, so its outcome must be
      success.

Exit status: 0 on success, 1 on a finding or an invalid input.

Standard library only. Run: python3 -I check.py --help
"""

import argparse
import fnmatch
import json
import re
import subprocess
import sys

VERSION_RE = re.compile(r"[0-9]+\.[0-9]+")
JOB_RE = re.compile(r"^[a-z][a-z0-9-]*$")
BRANCH_RE = re.compile(r"^(?![-/])(?!.*\.\.)(?!.*//)[A-Za-z0-9._/+@-]+(?<![./])$")
PATTERN_RE = re.compile(r"^(?!/)(?!.*\.\.)[A-Za-z0-9._/*?+@-]+$")
RESULTS = ("success", "failure", "cancelled", "skipped")
CAUSES = ("", "tool-error")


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


def parse_patterns(raw):
    """Reads docs-only-paths: glob patterns separated by commas or new lines.

    * matches inside one path segment, ? one character, and ** a segment that
    stands for any number of directories (zero included): "**/*.md" matches
    README.md and docs/a/b.md, "docs/**" everything under docs/. A pattern of
    wildcards only would skip every check, so it is refused.
    """
    patterns = [item.strip() for item in re.split(r"[\n,]", raw) if item.strip()]
    for pattern in patterns:
        if not PATTERN_RE.match(pattern):
            raise CheckError(f"docs-only-paths pattern {pattern!r} must be a relative glob of letters, digits and ._/*?+@-")
        if not re.search(r"[A-Za-z0-9._+@]", pattern):
            raise CheckError(f"docs-only-paths pattern {pattern!r} matches every file; name a directory or an extension")
    return patterns


def match_segments(pattern, parts):
    """True when the path segments match the pattern segments, ** standing for any number of segments."""
    reachable = {0}
    for segment in pattern:
        following = set()
        for index in reachable:
            if segment == "**":
                following.update(range(index, len(parts) + 1))
            elif index < len(parts) and fnmatch.fnmatchcase(parts[index], segment):
                following.add(index + 1)
        reachable = following
    return len(parts) in reachable


def matches_any(path, patterns):
    parts = path.split("/")
    return any(match_segments(pattern.split("/"), parts) for pattern in patterns)


def is_docs_only(files, patterns):
    """True when at least one file changed and every changed file matches a pattern."""
    return bool(patterns) and bool(files) and all(matches_any(path, patterns) for path in files)


def changed_files(base_ref):
    if not BRANCH_RE.match(base_ref):
        raise CheckError(f"base-ref must be a branch name, got {base_ref!r}")
    result = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", f"refs/remotes/origin/{base_ref}...HEAD"],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if result.returncode != 0:
        raise CheckError(
            f"git diff against origin/{base_ref} failed ({result.stderr.strip()}): check out with fetch-depth: 0"
        )
    return [line for line in result.stdout.splitlines() if line]


def detect_changes(raw_patterns, event_name, base_ref, dry_run, files=None):
    """Returns the outputs of the changes mode: docs-only true or false."""
    patterns = parse_patterns(raw_patterns)
    if dry_run not in ("true", "false"):
        raise CheckError("dry-run must be true or false")
    if not patterns or event_name != "pull_request" or dry_run == "true":
        return {"docs-only": "false"}
    if files is None:
        files = changed_files(base_ref)
    return {"docs-only": "true" if is_docs_only(files, patterns) else "false"}


def parse_jobs(raw):
    jobs = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(":")
        if len(parts) not in (3, 4) or not JOB_RE.match(parts[0]):
            raise CheckError(f"jobs line {line!r} must be <job>:<result>:<enabled>, with an optional :<cause>")
        name, result, enabled, cause = (*parts, "")[:4]
        if result not in RESULTS:
            raise CheckError(f"jobs line {line!r}: result must be one of {', '.join(RESULTS)}")
        if enabled not in ("true", "false"):
            raise CheckError(f"jobs line {line!r}: enabled must be true or false")
        if cause not in CAUSES:
            raise CheckError(f"jobs line {line!r}: cause must be empty or tool-error")
        jobs.append((name, result, enabled == "true", cause))
    if not jobs:
        raise CheckError("jobs must list at least one job")
    names = [job[0] for job in jobs]
    if len(set(names)) != len(names):
        raise CheckError("jobs lists a job twice")
    return jobs


def gate(raw):
    """Returns (ok, report lines) for the jobs input."""
    ok, report = True, []
    for name, result, enabled, cause in parse_jobs(raw):
        if result == "success":
            report.append(f"{name}: success")
        elif result == "skipped" and not enabled and cause:
            annotate("warning", f"job {name} did not finish its check: a tool error, not a finding. It is not required here")
            report.append(f"{name}: tool error (not required)")
        elif result == "skipped" and not enabled:
            report.append(f"{name}: skipped (disabled)")
        elif result == "skipped":
            ok = False
            annotate("error", f"job {name} was skipped although it is enabled")
            report.append(f"{name}: skipped although enabled")
        elif result == "failure" and cause:
            ok = False
            annotate("error", f"job {name} did not finish its check: a tool error, not a finding. Read its log, then run it again")
            report.append(f"{name}: tool error")
        else:
            ok = False
            annotate("error", f"job {name} did not succeed: {result}")
            report.append(f"{name}: {result}")
    return ok, report


def red_fixture(outcome, violations, expected, dry_run):
    """Returns the report line; raises CheckError unless the fixture failed as required."""
    if not re.fullmatch(r"[0-9]+", expected or ""):
        raise CheckError(f"expected-violations must be a whole number, got {expected!r}")
    if outcome not in ("success", "failure", "cancelled", "skipped"):
        raise CheckError(f"step-outcome must be a step outcome, got {outcome!r}")
    if dry_run == "true":
        if outcome != "success":
            raise CheckError("the check refused its inputs on the fixture")
        return "dry run: the fixture inputs are valid"
    if outcome != "failure":
        raise CheckError(f"the check did not fail on the fixture (outcome {outcome}); it must fail")
    if not re.fullmatch(r"[0-9]+", violations or ""):
        raise CheckError("the check failed without a violation count (an input error?)")
    count, want = int(violations), int(expected)
    if count < 1:
        raise CheckError("the check failed with no violation")
    if want and count != want:
        raise CheckError(f"the check found {count} violations on the fixture; expected {want}")
    return f"the check failed on the fixture with {count} violations, as required"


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
    if args.mode == "changes":
        outputs = detect_changes(args.docs_only_paths, args.event_name, args.base_ref, args.dry_run)
        append(args.github_output, "".join(f"{key}={value}\n" for key, value in outputs.items()))
        print(f"docs-only={outputs['docs-only']}")
        return 0
    if args.mode == "red-fixture":
        line = red_fixture(args.step_outcome, args.violations, args.expected_violations, args.dry_run)
        print(line)
        append(args.summary_file, f"### Red fixture\n\n- {line}\n")
        return 0
    ok, report = gate(args.jobs)
    for line in report:
        print(line)
    append(args.summary_file, "### Required jobs\n\n" + "".join(f"- {line}\n" for line in report))
    return 0 if ok else 1


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--mode", required=True, choices=("plan", "changes", "gate", "red-fixture"))
    parser.add_argument("--php-versions", default="")
    parser.add_argument("--php-versions-highest", default="")
    parser.add_argument("--static-checks-php", default="")
    parser.add_argument("--docs-only-paths", default="")
    parser.add_argument("--event-name", default="")
    parser.add_argument("--base-ref", default="")
    parser.add_argument("--dry-run", default="false")
    parser.add_argument("--jobs", default="")
    parser.add_argument("--step-outcome", default="")
    parser.add_argument("--violations", default="")
    parser.add_argument("--expected-violations", default="0")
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
