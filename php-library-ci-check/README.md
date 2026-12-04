# php-library-ci-check

The two small decisions of the `php-library-ci` workflow, as a script with unit tests instead of inline shell: it plans the PHP version matrix (`plan`) and gates the results of the required jobs (`gate`). Publishes and deletes nothing.

A composite action, `php-library-ci-check/action.yml`: it runs as a step of a job of the caller. It exists because a reusable workflow cannot reach a script of this repository, but a composite action can (`github.action_path`).

## What it does

- `mode: plan` validates `php-versions` (and `php-versions-highest` when set) as a JSON array of distinct `<major>.<minor>` strings, requires `static-checks-php` to be one of `php-versions` (otherwise no job would run the static checks), and prints `php-versions`, `php-versions-highest` (default: the checks versions) and `lowest-php-version`.
- `mode: gate` reads one `<job>:<result>:<enabled>` line per job from `jobs`. A job passes when its result is `success`, or `skipped` while it is not enabled. A job that was skipped although it is enabled, and any `failure`, `cancelled` or unknown result, fails the step. The report goes to the log and the job summary.

## What it deletes

Nothing. It writes only the step outputs and the job summary.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `mode` | required | `plan` or `gate`. |
| `php-versions` | empty | Mode `plan`: PHP versions of the checks job, JSON array of strings. |
| `php-versions-highest` | empty | Mode `plan`: PHP versions of the highest-dependencies job; empty uses `php-versions`. |
| `static-checks-php` | empty | Mode `plan`: the version that runs the static checks. |
| `jobs` | empty | Mode `gate`: one `<job>:<result>:<enabled>` line per required job. |

## Outputs

| Output | Meaning |
| --- | --- |
| `php-versions` | Mode `plan`: the checks versions, compact JSON. |
| `php-versions-highest` | Mode `plan`: the highest-dependencies versions, compact JSON. |
| `lowest-php-version` | Mode `plan`: the lowest of `php-versions`. |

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
