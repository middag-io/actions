# php-library-ci-check

The small decisions of the `php-library-ci` workflow, as a script with unit tests instead of inline shell: it plans the PHP version matrix (`plan`), tells a docs-only pull request (`changes`), gates the results of the required jobs (`gate`) and requires that a check failed on a red fixture (`red-fixture`). Publishes and deletes nothing.

A composite action, `php-library-ci-check/action.yml`: it runs as a step of a job of the caller. It exists because a reusable workflow cannot reach a script of this repository, but a composite action can (`github.action_path`).

## What it does

- `mode: plan` validates `php-versions` (and `php-versions-highest` when set) as a JSON array of distinct `<major>.<minor>` strings, requires `static-checks-php` to be one of `php-versions` (otherwise no job would run the static checks), and prints `php-versions`, `php-versions-highest` (default: the checks versions) and `lowest-php-version`.
- `mode: changes` sets `docs-only` to `true` when the event is a `pull_request`, `docs-only-paths` is not empty, at least one file changed and every changed file matches one pattern; otherwise `false` (a dry run included). The files are `git diff --name-only origin/<base-ref>...HEAD` of the checkout, which needs `fetch-depth: 0`. Patterns are globs relative to the root: `*` and `?` stay inside one path segment, `**` stands for any number of directories (`**/*.md` matches `README.md` and `docs/a/b.md`, `docs/**` everything under `docs/`). A pattern made only of wildcards is refused, because it would skip every check. The workflow skips its heavy jobs on a docs-only pull request and marks them disabled for the gate, so the skip is accepted only because this step said docs-only.
- `mode: red-fixture` reads the `step-outcome` of a check step that ran on a fixture that must fail (the step is allowed to fail) and its `violations` count. It passes only when the outcome is `failure` and the count is at least 1, or exactly `expected-violations` when that is not 0. A failure without a count (an input error) fails. With `dry-run: true` the check step only validated its inputs, so its outcome must be `success`.
- `mode: gate` reads one `<job>:<result>:<enabled>` line per job from `jobs`. A job passes when its result is `success`, or `skipped` while it is not enabled. A job that was skipped although it is enabled, and any `failure`, `cancelled` or unknown result, fails the step. An optional fourth field, `tool-error`, says that the check of the job did not finish: the job still fails the step, with a message that names a tool error and not a finding; on a job that is not enabled it gives a warning. The report goes to the log and the job summary.

## What it deletes

Nothing. It writes only the step outputs and the job summary.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `mode` | required | `plan`, `changes`, `gate` or `red-fixture`. |
| `php-versions` | empty | Mode `plan`: PHP versions of the checks job, JSON array of strings. |
| `php-versions-highest` | empty | Mode `plan`: PHP versions of the highest-dependencies job; empty uses `php-versions`. |
| `static-checks-php` | empty | Mode `plan`: the version that runs the static checks. |
| `docs-only-paths` | empty | Mode `changes`: documentation glob patterns, separated by commas or new lines. Empty means never docs-only. |
| `event-name` | empty | Mode `changes`: the event of the run; only `pull_request` can be docs-only. |
| `base-ref` | empty | Mode `changes`: base branch of the pull request. |
| `dry-run` | `false` | Mode `changes`: `true` reads no git history and gives `false`. Mode `red-fixture`: `true` requires a `success` outcome (the check only validated its inputs). |
| `jobs` | empty | Mode `gate`: one `<job>:<result>:<enabled>` line per required job, with an optional `:tool-error`. |
| `step-outcome` | empty | Mode `red-fixture`: the outcome of the check step on the fixture (`steps.<id>.outcome`). |
| `violations` | empty | Mode `red-fixture`: the violation count that the check step reported. |
| `expected-violations` | `0` | Mode `red-fixture`: the exact count required; `0` accepts any count from 1. |

## Outputs

| Output | Meaning |
| --- | --- |
| `php-versions` | Mode `plan`: the checks versions, compact JSON. |
| `php-versions-highest` | Mode `plan`: the highest-dependencies versions, compact JSON. |
| `lowest-php-version` | Mode `plan`: the lowest of `php-versions`. |
| `docs-only` | Mode `changes`: `true` or `false`. |

## Example

```yaml
  ci-required:
    if: ${{ always() }}
    needs: [checks, lowest]
    runs-on: ubuntu-24.04
    permissions:
      contents: read
    steps:
      - uses: <owner>/actions/php-library-ci-check@<sha40> # php-library-ci-check-vX.Y.Z
        with:
          mode: gate
          jobs: |
            checks:${{ needs.checks.result }}:true
            lowest:${{ needs.lowest.result }}:${{ inputs.lowest }}
```

## Variables and secrets

None. The component reads no variable and no secret.

## Permissions

None needed beyond what the calling job has; the component reads no repository content.
