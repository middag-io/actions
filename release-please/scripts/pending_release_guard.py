"""Fails before release-please runs when a pending release cannot be created.

release-please creates a release with POST /releases and the merge commit of
the Release PR as target_commitish. With a GitHub App token that has no
"workflows" permission, GitHub rejects the request with 403 "Resource not
accessible by integration" when the .github/workflows of that commit differ
from the tip of the target branch because a workflow file that exists at the
target was modified, deleted or renamed afterwards. A workflow file merely
added afterwards does not trigger it.

This guard runs first and replaces the generic 403 with a clear error:

1. It lists the merged pull requests labelled "autorelease: pending" (the mark
   release-please leaves on a Release PR whose releases are not created yet)
   whose base is the target branch.
2. For each, it lists .github/workflows at the merge commit and at the tip of
   the target branch (GitHub contents API, one request each) and compares the
   blob of each file name. A name present at the merge commit that is absent at
   the tip (deleted, or renamed: the old name is gone) or has another blob
   (modified) blocks the release. A name only at the tip (added) never blocks.
3. For a blocked pull request it derives the release tags: the packages whose
   version in the manifest at the merge commit differs from the manifest at its
   first parent, named with the configuration at the merge commit (the same
   naming rules as release-please), keeping those whose tag does not exist. If
   every tag exists, the release is not pending and the pull request is
   ignored. If the tags cannot be determined, a warning is printed and the
   pull request is ignored: release-please runs as before.

Exit status: 0 when nothing blocks (and always in a dry run, or with the guard
turned off), 1 on a blocked release or an invalid input.

Standard library only; runs the gh CLI with GH_TOKEN. Run: python3 -I pending_release_guard.py --help
"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import urllib.parse

WORKFLOWS_DIR = ".github/workflows"
LABEL = "autorelease: pending"
PATH_RE = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$))[A-Za-z0-9._/-]+$")
BRANCH_RE = re.compile(r"^(?!/)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]+(?<!/)$")
REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
MAX_PAGES = 5
UNRELEASED = "0.0.0"


class GuardError(Exception):
    """A problem in the inputs or in an API answer."""


def parse_bool(name, value):
    if value in ("true", "false"):
        return value == "true"
    raise GuardError(f"input {name} must be true or false, got {value!r}")


def gh_api(path):
    """Returns the JSON answer of GET path with the gh CLI, or None on a 404."""
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8", check=False)
    if result.returncode != 0:
        if "404" in result.stderr or "Not Found" in result.stderr:
            return None
        raise GuardError(f"gh api {path} failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def quote(value):
    return urllib.parse.quote(value, safe="/")


def list_workflows(api, repo, ref):
    """Returns {file name: blob sha} of .github/workflows at ref ({} when the directory is absent)."""
    listing = api(f"repos/{repo}/contents/{WORKFLOWS_DIR}?ref={quote(ref)}")
    if not isinstance(listing, list):
        return {}
    return {item["name"]: item["sha"] for item in listing if item.get("type") == "file"}


def blocking_changes(at_target, at_tip):
    """Returns ["<path> (modified|deleted)"] of the files that exist at the target and differ at the tip."""
    changes = []
    for name in sorted(at_target):
        if name not in at_tip:
            changes.append(f"{WORKFLOWS_DIR}/{name} (deleted or renamed)")
        elif at_tip[name] != at_target[name]:
            changes.append(f"{WORKFLOWS_DIR}/{name} (modified)")
    return changes


def option(config, package, key, default):
    packages = config.get("packages")
    options = packages.get(package) if isinstance(packages, dict) else None
    if isinstance(options, dict) and key in options:
        return options[key]
    return config.get(key, default)


def tag_name(config, package, version):
    """The release tag release-please gives version of package: [<component><separator>][v]<version>."""
    component = option(config, package, "component", "")
    include_component = option(config, package, "include-component-in-tag", True)
    separator = option(config, package, "tag-separator", "-")
    include_v = option(config, package, "include-v-in-tag", True)
    prefix = f"{component}{separator}" if component and include_component is not False else ""
    return f"{prefix}{'v' if include_v is not False else ''}{version}"


def read_json_file(api, repo, path, ref):
    answer = api(f"repos/{repo}/contents/{quote(path)}?ref={quote(ref)}")
    if not isinstance(answer, dict) or "content" not in answer:
        return None
    data = json.loads(base64.b64decode(answer["content"]).decode("utf-8"))
    return data if isinstance(data, dict) else None


def pending_tags(api, repo, merge_sha, config_file, manifest_file):
    """Returns the missing release tags of the Release PR merged as merge_sha, or None when undeterminable."""
    commit = api(f"repos/{repo}/commits/{merge_sha}")
    parents = commit.get("parents") if isinstance(commit, dict) else None
    if not parents:
        return None
    config = read_json_file(api, repo, config_file, merge_sha)
    after = read_json_file(api, repo, manifest_file, merge_sha)
    before = read_json_file(api, repo, manifest_file, parents[0]["sha"])
    if config is None or after is None or before is None:
        return None
    tags = []
    for package in sorted(after):
        version = after[package]
        if not isinstance(version, str) or version == UNRELEASED or before.get(package) == version:
            continue
        tag = tag_name(config, package, version)
        refs = api(f"repos/{repo}/git/matching-refs/tags/{quote(tag)}") or []
        if not any(item.get("ref") == f"refs/tags/{tag}" for item in refs):
            tags.append(tag)
    return tags


def merged_pending_prs(api, repo, target_branch):
    """Returns [(number, merge commit sha)] of merged pull requests into target_branch labelled as pending.

    Reads the pulls API, which a token with pull-requests read can reach; the
    issues API would need an issues permission that a release App may not have.
    """
    found = []
    base = urllib.parse.quote(target_branch, safe="")
    for page in range(1, MAX_PAGES + 1):
        pulls = api(f"repos/{repo}/pulls?state=closed&base={base}&sort=updated&direction=desc&per_page=100&page={page}") or []
        for pull in pulls:
            labels = {label.get("name") for label in pull.get("labels") or [] if isinstance(label, dict)}
            if LABEL not in labels or not pull.get("merged_at"):
                continue
            found.append((pull["number"], pull["merge_commit_sha"]))
        if len(pulls) < 100:
            break
    return found


def recovery(tags, sha):
    names = ", ".join(tags)
    return (
        f"a maintainer creates the release in the GitHub UI (or gh release create {tags[0]} --target {sha} with their "
        "own token), then re-runs this workflow; release-please then finds the tag and continues. "
        f"Do not merge further workflow changes before {names} exists."
    )


def check(api, repo, target_branch, config_file, manifest_file):
    """Returns the error messages, one per blocked Release PR."""
    if not target_branch:
        target_branch = (api(f"repos/{repo}") or {}).get("default_branch", "")
    ref = api(f"repos/{repo}/git/ref/heads/{quote(target_branch)}") if target_branch else None
    if not isinstance(ref, dict):
        raise GuardError(f"cannot read the branch {target_branch!r} of {repo}")
    tip = ref["object"]["sha"]
    at_tip = None
    errors = []
    for number, merge_sha in merged_pending_prs(api, repo, target_branch):
        at_tip = list_workflows(api, repo, tip) if at_tip is None else at_tip
        changes = blocking_changes(list_workflows(api, repo, merge_sha), at_tip)
        if not changes:
            continue
        tags = pending_tags(api, repo, merge_sha, config_file, manifest_file)
        if tags is None:
            annotate("warning", f"pull request {number} (merge commit {merge_sha}) is pending and its workflows differ "
                                "from the branch tip, but its release tags cannot be determined; release-please runs "
                                "and may fail with 403")
            continue
        if not tags:
            print(f"pull request {number}: workflows changed since its merge commit, but every release tag exists")
            continue
        errors.append(
            f"release {', '.join(tags)} cannot be created by release-please: the Release PR {number} merged as "
            f"{merge_sha}, and the workflow files {', '.join(changes)} differ between that commit and {target_branch} "
            f"({tip}). The release App token has no workflows permission, so GitHub rejects the release with 403 "
            f"Resource not accessible by integration. Recovery: {recovery(tags, merge_sha)}"
        )
    return errors


def annotate(level, message):
    text = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level}::{text}")


def run(args, api=gh_api):
    enabled = parse_bool("check-blocked-releases", args.enabled)
    dry_run = parse_bool("dry-run", args.dry_run)
    if not REPO_RE.match(args.repo):
        raise GuardError(f"repository must be owner/name, got {args.repo!r}")
    if args.target_branch and not BRANCH_RE.match(args.target_branch):
        raise GuardError(f"input target-branch is not a valid branch name: {args.target_branch!r}")
    for name in ("config-file", "manifest-file"):
        value = getattr(args, name.replace("-", "_"))
        if not PATH_RE.match(value):
            raise GuardError(f"input {name} must be a path relative to the repository root, got {value!r}")
    if not enabled:
        print("check-blocked-releases is false: the guard is off")
        return 0
    if dry_run:
        print(f"dry run: would look for merged release pull requests labelled {LABEL!r} into "
              f"{args.target_branch or 'the default branch'} and compare {WORKFLOWS_DIR} between their merge commit "
              "and the branch tip; no API call made")
        return 0
    errors = check(api, args.repo, args.target_branch, args.config_file, args.manifest_file)
    for message in errors:
        annotate("error", message)
    if args.summary_file and errors:
        with open(args.summary_file, "a", encoding="utf-8") as handle:
            handle.write("## Release blocked by a workflow change\n\n" + "\n\n".join(errors) + "\n")
    if not errors:
        print("no pending release is blocked by a workflow change")
    return 1 if errors else 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--target-branch", default="")
    parser.add_argument("--config-file", default="release-please-config.json")
    parser.add_argument("--manifest-file", default=".release-please-manifest.json")
    parser.add_argument("--enabled", default="true")
    parser.add_argument("--dry-run", default="false")
    parser.add_argument("--summary-file", default="")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except GuardError as error:
        annotate("error", str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
