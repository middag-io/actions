# github-release-major-check

Checks that a pull request asks for a new MAJOR version only explicitly. release-please cuts a MAJOR from a `!` in a Conventional Commits header or from a `BREAKING CHANGE:` footer; with this check, a breaking change marker passes only when the pull request also carries a `Release-As: X.0.0` footer (or `Release-As: X.0.0-rc.N`, a release candidate of it), with `X` above the MAJOR of the package version in the release-please manifest of the base commit. A `0.x` package that sets `bump-minor-pre-major` is the exception ([below](#a-breaking-change-on-0x)). Publishes nothing.

A composite action, `github-release-major-check/action.yml`: it runs the check in a job of the caller, on a checkout the caller made (with the history of the base and head commits).

## What it does

1. Validates the inputs before anything else: `manifest-file` and `package` (relative paths), the title, and outside a dry run the full SHAs of the base and head commits.
2. Reads the version of `package` from the release-please manifest **at the base commit** (`git show <base>:<manifest-file>`).
3. Reads the pull request title and every commit `base..head` that is not a merge commit (`git log`). A pull request kept current by merging the base branch into it is checked on its own commits only: the merge commits and the commits they bring from the base branch are skipped.
4. Reads every `Release-As:` footer of those commits (any case) and fails when one:
   - is not a SemVer version (a leading `v` is accepted);
   - raises the MAJOR to anything but `X.0.0` or `X.0.0-rc.N` (for example `3.1.0`, `3.0.0-beta.1` or `3.0.0-rc.0` on `2.4.1`; `N` is a number from 1 with no leading zero);
   - is not above the base version (for example `2.4.1` or `1.9.0` on `2.4.1`).

   A `Release-As:` of a MINOR or a PATCH above the base version passes. Two different MAJOR footers in one pull request fail (`3.0.0-rc.1` and `3.0.0` included).

A release candidate of a new MAJOR is accepted exactly where `X.0.0` is: `Release-As: 3.0.0-rc.1` on `2.4.1` satisfies a breaking change marker, and `release-as-major` is then `3.0.0-rc.1`. With the package already at `3.0.0-rc.1`, `Release-As: 3.0.0-rc.2` and `Release-As: 3.0.0` are ordinary versions above the base (they pass); a further breaking change then needs `Release-As: 4.0.0`.
5. Reads the Conventional Commits header of the title and of each commit (`!` before `:`) and its `BREAKING CHANGE:` or `BREAKING-CHANGE:` footer. When no commit carries a valid `Release-As: X.0.0` above the base MAJOR, each breaking change marker is a finding. The match is lenient, so that it recognises at least what the release tooling reads as a breaking change: the type in any case, white space around the scope, `!` and `:` (`feat (api) ! : x`), and white space before the colon of a footer (`BREAKING CHANGE : x`).
6. Every other message passes, a message that is not a Conventional Commit included (`Revert "..."`, for example): this component gates the MAJOR, not the commit format.

The title carries no footer: release-please reads `Release-As:` from the commits that reach the base branch. Merge the pull request with a merge commit, so that its commits, and the footer, reach the base branch as they are.

Each finding is an error annotation that names the title or the commit, followed by what to do: add a commit with the footer `Release-As: X.0.0` (an empty commit is enough) when the change is meant to start a new MAJOR, or keep the change compatible otherwise. A commit with the wrong type is not rewritten: its change goes to a new pull request with the right type.

In a dry run (`dry-run: true`) the manifest and the configuration are read from the workspace, only the title is checked, no git history is read, and findings are warnings: the run never fails on them.

### A breaking change on `0.x`

On a `0.x` version, release-please has an option for a breaking change: with `"bump-minor-pre-major": true` it raises only the MINOR (`0.9.3` to `0.10.0`), and without it the change cuts `1.0.0`. The check follows that option:

| `bump-minor-pre-major` of the package | Breaking change on `0.9.3` | `1.0.0` |
| --- | --- | --- |
| `true` | passes; the next release is `0.10.0` | only with `Release-As: 1.0.0` |
| absent or `false` | fails without `Release-As: 1.0.0` | only with `Release-As: 1.0.0` |

- The option is read from `config-file` **at the base commit**, like the manifest: a pull request cannot turn it on for itself.
- A key of the package wins over the same key at the top level of the file, as in release-please.
- The option counts only with the `versioning` strategies `default` (also when the key is absent) and `prerelease`, the ones that use it.
- Without the file, without the package in it, or from `1.0.0` on, nothing changes: the marker needs the footer.

## What it deletes

Nothing. The component writes no file in the repository and publishes nothing.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `manifest-file` | `.release-please-manifest.json` | release-please manifest, read at the base commit. |
| `config-file` | `release-please-config.json` | release-please configuration, read at the base commit and only for a `0.x` version. |
| `package` | `.` | Key of the package in the manifest: `.` for a single package, the package folder in a monorepo. |
| `title` | none (required) | Title to check. |
| `base-sha` | empty | Full SHA of the base commit; required unless `dry-run`. |
| `head-sha` | empty | Full SHA of the head commit; required unless `dry-run`. |
| `dry-run` | `false` | Check the title against the manifest of the workspace; report only. |

A monorepo with several packages calls the component once per package, each with its own `package`. The calling jobs run in parallel (see "Concurrency").

## Outputs

| Output | Meaning |
| --- | --- |
| `version` | Version of the package in the manifest of the base commit. |
| `release-as-major` | The new MAJOR named by a `Release-As:` footer of the pull request (`X.0.0` or `X.0.0-rc.N`), or empty. |
| `result` | `pass` or `fail`. |
| `findings` | Number of findings. |

## Variables and secrets

None.

## Permissions

The caller grants `contents: read` to the calling job. The component asks for nothing more: the title and the SHAs come from the event, the commits and the manifest from the checkout.

## Monorepo

A monorepo caller runs one step per package, each with a distinct `package` (and its own step `id` to read the outputs). The component writes nothing outside the job.

## Triggers

The calling workflow runs on `pull_request` with the types `opened`, `edited` (a new title), `synchronize` (new commits) and `reopened`. Make the check required in the ruleset of the base branch, so that a pull request cannot merge while it fails. The status check context is the name of the calling job. The ruleset entry must match it exactly.

The release pull request of release-please passes: its title and its one commit carry no breaking change marker and no footer.

## Example

Reference the component by its major tag `github-release-major-check-v1`. A fork and a caller outside the maintainer organization pin the full commit SHA of a release tag instead, with the tag as a comment (`@<sha40> # github-release-major-check-vX.Y.Z`). Find the SHA with `gh api repos/<owner>/actions/git/ref/tags/github-release-major-check-vX.Y.Z` (dereference an annotated tag).

```yaml
steps:
  - uses: actions/checkout@<sha40> # vX.Y.Z
    with:
      ref: ${{ github.event.pull_request.head.sha }}
      fetch-depth: 0
      persist-credentials: false
  - uses: <owner>/actions/github-release-major-check@github-release-major-check-v1
    with:
      title: ${{ github.event.pull_request.title }}
      base-sha: ${{ github.event.pull_request.base.sha }}
      head-sha: ${{ github.event.pull_request.head.sha }}
```
