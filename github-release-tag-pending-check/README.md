# github-release-tag-pending-check

Fails a pull request that changes a workflow file while a release of the base branch is pending: the Release PR has merged, and its tag does not exist yet. Publishes and deletes nothing.

A composite action, `github-release-tag-pending-check/action.yml`: it runs as a step of a job of the caller, on a checkout with the full history and the tags (see "Example").

## Why

release-please creates a release with `POST /releases`, using the merge commit of the Release PR as `target_commitish`. When the GitHub App token has no `workflows` permission, GitHub answers `403 Resource not accessible by integration` if the `.github/workflows` of that target commit differ from the tip of the branch because a workflow file that exists at the target was modified afterwards (and also when one was deleted or renamed). A workflow file merely added on the branch afterwards does not trigger it. The release is then not created, and the Release PR stays labelled `autorelease: pending`.

This component is the prevention: the pull request that would open that window cannot merge until the tag exists. The `release-please` component adds the detection of a window that was opened anyway (see its README, "A release blocked by a workflow change").

## What it does

1. Validates the inputs before anything else. A dry run stops after printing the tags it would check.
2. Skips (passes) a pull request whose head branch starts with `release-please--`: the Release PR itself is exempt.
3. Reads the release-please manifest and configuration **at the tip of the base branch** (`refs/remotes/origin/<base-ref>`) and derives the release tag of each package version the way release-please names it, from `release-please-config.json`: `<component><tag-separator>[v]<version>`, where the component part is present only when the package has a `component` and `include-component-in-tag` is not `false`, `v` is present unless `include-v-in-tag` is `false`, and `tag-separator` defaults to `-`. A package option overrides the top-level one. A root package (`.`) without a component gets `v<version>`. A package at version `0.0.0` was never released and is skipped.
4. Lists the tags of the checkout (`git tag --list`). A tag that is missing is pending.
5. Lists the files that the pull request changes: `git diff --name-only <base>...<head>` (the merge base with the base branch, so what landed on the base after the branch point is not counted), or the list of the `changed-files` input.
6. Fails when at least one tag is pending **and** at least one changed file is under `.github/workflows/` (any status, added files included: the check is conservative). The error reads `release <tag> is pending (Release PR merged, tag not created yet); merge this pull request after the tag exists`, followed by how to recover, and lists the workflow files.

The tags come from the local checkout, so the caller checks out with `fetch-depth: 0` and `fetch-tags: true`. A check that has to read the remote instead can run `git fetch --tags origin` first: the component never contacts the network itself.

If the tag naming of the repository differs from what `release-please-config.json` says (tags created by hand in another format), the check reports a version as pending for good. Fix the configuration, or create the tag the configuration implies.

In a dry run (`dry-run: true`) the manifest and the configuration are read from the workspace, the tags that would be checked are printed, no git history is read, and `result` is `skip`.

## What it deletes

Nothing. The component writes no file in the repository and creates no tag, release or comment.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `path` | `.` | Directory of the checkout (the repository root), relative to the workspace. |
| `manifest-file` | `.release-please-manifest.json` | release-please manifest, relative to `path`, read at the tip of the base branch. |
| `config-file` | `release-please-config.json` | release-please configuration, relative to `path`, read at the tip of the base branch. |
| `base-ref` | empty | Name of the base branch, read as `refs/remotes/origin/<base-ref>`; required unless `dry-run`. |
| `head-ref` | empty | Name of the head branch of the pull request; `release-please--*` is exempt. |
| `head-sha` | empty | Full SHA of the head commit; empty uses `HEAD` of the checkout. |
| `changed-files` | empty | Changed files, separated by new lines or commas; empty computes them with `git diff`. |
| `dry-run` | `false` | Report the tags only. |

## Outputs

| Output | Meaning |
| --- | --- |
| `result` | `pass`, `fail`, or `skip` (Release PR, or dry run). |
| `pending-tags` | JSON array of the tags that do not exist yet. |
| `workflow-files` | JSON array of the changed files under `.github/workflows/`. |

## Variables and secrets

None. The component reads no variable and no secret.

## Permissions

The caller grants `contents: read` to the calling job. The component asks for nothing more.

## Example

Add the job to the required checks of the repository. On a pull request, with `github.head_ref` and `github.base_ref`:

```yaml
jobs:
  release-tag-pending:
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
    steps:
      - name: Check out the repository with its history and tags
        uses: actions/checkout@<sha40> # vX.Y.Z
        with:
          fetch-depth: 0
          fetch-tags: true
          persist-credentials: false

      - name: Check for a pending release
        uses: <owner>/actions/github-release-tag-pending-check@github-release-tag-pending-check-v1
        with:
          base-ref: ${{ github.base_ref }}
          head-ref: ${{ github.head_ref }}
          head-sha: ${{ github.event.pull_request.head.sha }}
```

The check is `pass` for every pull request while no release is pending, so it is safe to require.

Reference the component by its major tag `github-release-tag-pending-check-v1`. A fork and a caller outside the maintainer organization pin the full commit SHA of a release tag instead, with the tag as a comment (`@<sha40> # github-release-tag-pending-check-vX.Y.Z`). Find the SHA with `gh api repos/<owner>/actions/git/ref/tags/github-release-tag-pending-check-vX.Y.Z` (dereference an annotated tag).
