"""Fails a pull request that changes a workflow while a release is pending.

release-please creates a release (POST /releases with target_commitish set to
the merge commit of the Release PR) after the Release PR merged. When the
GitHub App token has no "workflows" permission, GitHub rejects that request
with 403 "Resource not accessible by integration" if the target commit holds
a version of .github/workflows that differs from the tip of the branch. A pull
request that changes a workflow between the merge of the Release PR and the
creation of the tag therefore blocks the release.

This check is the prevention. It reads, at the tip of the base branch, the
version of each package of the release-please manifest, derives the release
tag of each (release-please naming from the configuration), and finds the
tags that do not exist yet: the release of that version is pending. When the
pull request changes any file under .github/workflows/, it fails and names the
pending tags. The Release PR itself (head branch "release-please--...") is
exempt.

Reads only the local checkout: the base branch as refs/remotes/origin/<base-ref>
and the tags as refs/tags/* (git tag --list), so the caller checks out with
fetch-depth: 0 and fetch-tags: true. The changed files are
"git diff --name-only <merge base>...<head>" unless the caller passes them.

A package at version 0.0.0 has never been released and is skipped.

Exit status: 0 when the pull request passes (and always in a dry run, which only
reports), 1 on a finding or an invalid input.

Standard library only. Run: python3 -I check.py --help
"""

import argparse
import json
import os
import re
import subprocess
import sys

WORKFLOWS_PREFIX = ".github/workflows/"
RELEASE_BRANCH_PREFIX = "release-please--"
PATH_RE = re.compile(r"^(\.|(?!/)(?!.*(?:^|/)\.\.(?:/|$))[A-Za-z0-9._/-]+)$")
BRANCH_RE = re.compile(r"^(?![-/])(?!.*\.\.)(?!.*//)(?!.*@\{)[A-Za-z0-9._/+@-]+(?<![./])(?<!\.lock)$")
SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
VERSION_RE = re.compile(r"^[0-9A-Za-z.+-]+$")
UNRELEASED = "0.0.0"


class CheckError(Exception):
    """A problem in the inputs or in the files they point to."""


def parse_bool(name, value):
    if value in ("true", "false"):
        return value == "true"
    raise CheckError(f"input {name} must be true or false, got {value!r}")


def parse_json_object(label, text):
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise CheckError(f"{label} is not valid JSON ({error})") from error
    if not isinstance(data, dict):
        raise CheckError(f"{label} must hold a JSON object")
    return data


def option(config, package, key, default):
    """Returns a release-please option: the package value, else the top-level one, else default."""
    packages = config.get("packages")
    options = packages.get(package) if isinstance(packages, dict) else None
    if isinstance(options, dict) and key in options:
        return options[key]
    return config.get(key, default)


def tag_name(config, package, version):
    """Returns the release tag release-please gives version of package.

    <component><separator>[v]<version>: the component part only when the
    package has a component and include-component-in-tag is not false; the "v"
    unless include-v-in-tag is false; the separator defaults to "-".
    """
    component = option(config, package, "component", "")
    include_component = option(config, package, "include-component-in-tag", True)
    separator = option(config, package, "tag-separator", "-")
    include_v = option(config, package, "include-v-in-tag", True)
    prefix = f"{component}{separator}" if component and include_component is not False else ""
    return f"{prefix}{'v' if include_v is not False else ''}{version}"


def pending_tags(config, manifest, existing_tags):
    """Returns [(package, version, tag)] of the manifest versions whose tag does not exist."""
    pending = []
    for package in sorted(manifest):
        version = manifest[package]
        if not isinstance(version, str) or not VERSION_RE.match(version):
            raise CheckError(f"the version of {package!r} in the manifest must be a version string, got {version!r}")
        if version == UNRELEASED:
            continue
        tag = tag_name(config, package, version)
        if tag not in existing_tags:
            pending.append((package, version, tag))
    return pending


def workflow_changes(changed_files):
    return sorted({path for path in changed_files if path.startswith(WORKFLOWS_PREFIX)})


def is_release_pr(head_ref):
    return head_ref.startswith(RELEASE_BRANCH_PREFIX)


def guidance(tags):
    names = ", ".join(tags)
    return (
        f"release {names} is pending (Release PR merged, tag not created yet); merge this pull request after the tag "
        "exists. A change to a workflow file before the release exists makes GitHub reject the release that "
        "release-please creates (403 Resource not accessible by integration), because the App token has no "
        "workflows permission. How to proceed: wait for the release workflow to finish and re-run this check. If "
        "the release workflow already failed, a maintainer creates the release with their own token (in the GitHub "
        "UI, or gh release create <tag> --target <merge commit of the Release PR>) and re-runs the release workflow; "
        "release-please then finds the tag and continues."
    )


def annotate(level, message):
    text = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level}::{text}")


def write_outputs(path, outputs):
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in outputs.items():
            handle.write(f"{key}={value}\n")


def write_summary(path, lines):
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def run_git(directory, *args):
    result = subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True, encoding="utf-8", check=False)
    if result.returncode != 0:
        raise CheckError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def load_inputs(args):
    dry_run = parse_bool("dry-run", args.dry_run)
    for name in ("path", "manifest-file", "config-file"):
        value = getattr(args, name.replace("-", "_"))
        if not PATH_RE.match(value):
            raise CheckError(f"input {name} must be a path relative to the checkout, got {value!r}")
    if not dry_run:
        if not BRANCH_RE.match(args.base_ref):
            raise CheckError(f"input base-ref must be a branch name; run this check on a pull_request event, got {args.base_ref!r}")
        if args.head_sha and not SHA_RE.match(args.head_sha):
            raise CheckError("input head-sha must be empty or a full commit SHA")
    if args.head_ref and not BRANCH_RE.match(args.head_ref):
        raise CheckError(f"input head-ref must be a branch name, got {args.head_ref!r}")
    return dry_run


def split_files(text):
    return [item.strip() for item in re.split(r"[\n,]", text) if item.strip()]


def check(args, git=None):
    """Runs the check; returns the exit status."""
    dry_run = load_inputs(args)
    directory = os.path.join(args.workspace, args.path)
    outputs = {"result": "skip", "pending-tags": "[]", "workflow-files": "[]"}

    if dry_run:
        manifest_path = os.path.join(directory, args.manifest_file)
        config_path = os.path.join(directory, args.config_file)
        for label, path in (("manifest-file", manifest_path), ("config-file", config_path)):
            if not os.path.isfile(path):
                raise CheckError(f"input {label}: file {path} not found in the workspace")
        with open(manifest_path, encoding="utf-8") as handle:
            manifest = parse_json_object(args.manifest_file, handle.read())
        with open(config_path, encoding="utf-8") as handle:
            config = parse_json_object(args.config_file, handle.read())
        tags = [tag_name(config, package, manifest[package]) for package in sorted(manifest) if manifest[package] != UNRELEASED]
        print(f"dry run: would check the release tag(s) {', '.join(tags) or '(none)'} against the tags of the checkout; "
              "no git history read, nothing checked")
        write_outputs(args.github_output, outputs)
        return 0

    git = git or (lambda *a: run_git(directory, *a))
    if args.head_ref and is_release_pr(args.head_ref):
        print(f"{args.head_ref} is a release-please Release PR: exempt")
        write_outputs(args.github_output, outputs)
        return 0

    base = f"refs/remotes/origin/{args.base_ref}"
    if base not in git("for-each-ref", "--format=%(refname)", base).split():
        raise CheckError(f"{base} not found: check out the repository with its full history and tags (fetch-depth: 0)")
    manifest = parse_json_object(args.manifest_file, git("show", f"{base}:./{args.manifest_file}"))
    config = parse_json_object(args.config_file, git("show", f"{base}:./{args.config_file}"))
    existing = set(git("tag", "--list").split())
    pending = pending_tags(config, manifest, existing)

    if args.changed_files:
        changed = split_files(args.changed_files)
    else:
        head = args.head_sha or "HEAD"
        changed = [line for line in git("diff", "--name-only", f"{base}...{head}").splitlines() if line]
    workflows = workflow_changes(changed)
    tags = [tag for _package, _version, tag in pending]
    outputs.update({"pending-tags": json.dumps(tags), "workflow-files": json.dumps(workflows)})
    print(f"{len(tags)} pending release tag(s): {', '.join(tags) or '(none)'}; {len(workflows)} workflow file(s) changed")

    failed = bool(tags and workflows)
    outputs["result"] = "fail" if failed else "pass"
    write_outputs(args.github_output, outputs)
    if failed:
        annotate("error", guidance(tags))
        annotate("error", "workflow files changed by this pull request: " + ", ".join(workflows))
        write_summary(args.summary_file, ["## Release pending", "", guidance(tags), "", *[f"- `{path}`" for path in workflows]])
    return 1 if failed else 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--path", default=".")
    parser.add_argument("--manifest-file", default=".release-please-manifest.json")
    parser.add_argument("--config-file", default="release-please-config.json")
    parser.add_argument("--base-ref", default="")
    parser.add_argument("--head-ref", default="")
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--changed-files", default="")
    parser.add_argument("--dry-run", default="false")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--github-output", default="")
    parser.add_argument("--summary-file", default="")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return check(args)
    except CheckError as error:
        annotate("error", str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
