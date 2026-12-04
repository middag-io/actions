# php-oss-purity-check

Fails when an open-source PHP package depends on, calls or imports something that its denylist forbids, for example a proprietary package. Publishes and deletes nothing.

A composite action, `php-oss-purity-check/action.yml`: it runs as a step of a job of the caller, after `actions/checkout`. It needs neither PHP nor Composer: it reads the files with the Python of the runner.

The component has no denylist of its own. The caller sets every list in `with:`, and at least one of `forbidden-packages`, `forbidden-binaries` and `forbidden-namespaces` must be non-empty.

## What it does

1. Validates the inputs before anything else: `path` stays inside the checkout and holds a `composer.json`; each regular expression compiles; each namespace is a PHP namespace prefix; at least one denylist is set. A dry run stops after printing the plan.
2. Scans, and only these files (prose such as a README is never read):
   - `composer.json`: `require` and `require-dev` against `forbidden-packages`, and the commands of `scripts` against `forbidden-binaries`;
   - `composer.lock` (when present): `packages` and `packages-dev` against `forbidden-packages`, so a transitive dependency fails;
   - every file under `bin/` against `forbidden-binaries`, and in every `.github/workflows/*.yml` or `*.yaml` only the `run:` values (a one-line value, or a `|`/`>` block with its indented lines) against the same list. A `with:` input such as `forbidden-binaries: acme-dev-tools`, a step `name:` and a comment are not invocations and are never read, so a caller can declare the list in its own workflow. `forbidden-packages` and `forbidden-namespaces` never read workflows;
   - every `*.php` file under `source-directories` against `forbidden-namespaces`.
3. Prints each hit as `file:line: reason` in the log, writes the same list to the job summary and fails when there is at least one hit.

Matching rules:

- A forbidden package is a name or a regular expression that must match the whole name, ignoring case: `acme/core` matches only that package, `acme/.*` matches every package of the vendor.
- A forbidden binary matches as a whole word: `acme-tool` matches `vendor/bin/acme-tool build` and not `acme-tool-extra`.
- A forbidden namespace matches the prefix as written (`Vendor\Package`) or doubled in a string (`Vendor\\Package`), and not a longer name (`Vendor\PackageExtra`) nor a namespace that merely ends the same way (`Other\Vendor\Package`).

Paths in the report are relative to `path`.

## What it deletes

Nothing. The component writes no file besides the job summary and the step outputs.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `path` | `.` | Directory of the package, relative to the checkout. |
| `forbidden-packages` | empty | Composer package names or regular expressions (whole name), separated by commas or new lines. |
| `forbidden-binaries` | empty | Binary names, separated by commas or new lines. |
| `forbidden-namespaces` | empty | PHP namespace prefixes, separated by commas or new lines. |
| `source-directories` | `src, classes` | PHP source directories, relative to `path`. A missing one is skipped. |
| `dry-run` | `false` | Validate and print the plan only. |

## Outputs

| Output | Meaning |
| --- | --- |
| `violations` | Number of violations found (empty in a dry run). |
| `scanned-files` | Number of files read (empty in a dry run). |

## Variables and secrets

The action reads no variable and no secret. A caller that keeps a list in a variable passes it in `with:`, for example `forbidden-packages: ${{ vars.PHP_OSS_PURITY_CHECK_FORBIDDEN_PACKAGES }}`.

## Permissions

The caller grants `contents: read` to the calling job. The component asks for nothing more.

## Example

Reference the component by its major tag `php-oss-purity-check-v1`. A fork and a caller outside the maintainer organization pin the full commit SHA of a release tag instead, with the tag as a comment (`@<sha40> # php-oss-purity-check-vX.Y.Z`). Find the SHA with `gh api repos/<owner>/actions/git/ref/tags/php-oss-purity-check-vX.Y.Z` (dereference an annotated tag).

```yaml
permissions: {}

jobs:
  purity:
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@<sha40> # vX.Y.Z
        with:
          persist-credentials: false
      - uses: <owner>/actions/php-oss-purity-check@php-oss-purity-check-v1
        with:
          forbidden-packages: |
            acme/core
            acme/licensing
          forbidden-binaries: acme-dev-tools
          forbidden-namespaces: |
            Acme\Core
            Acme\Licensing
          source-directories: src, classes
```

A hit looks like this in the log and in the job summary:

```text
composer.json:8: require-dev declares the forbidden package acme/dev-tools
composer.lock:412: packages locks the forbidden package acme/licensing
classes/Service.php:5: uses the forbidden namespace Acme\Core
```
