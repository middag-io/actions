# php-oss-purity-check

Fails when an open-source PHP package leaves its allowlist: a runtime dependency, or an imported namespace, that is not the library's own, PHP core or an allowed package. Publishes and deletes nothing.

A composite action, `php-oss-purity-check/action.yml`: it runs as a step of a job of the caller, after `actions/checkout`. It needs neither PHP nor Composer: it reads the files with the Python of the runner.

The component has no list of its own. The caller sets `allowed-packages` in `with:`; an empty list fails (the `php-library-ci` workflow skips this check only with `purity: false`).

## What it does

1. Validates the inputs before anything else: `path` stays inside the checkout and holds a `composer.json`; `allowed-packages` is not empty and holds package names or globs; the source directories stay inside `path`. A dry run stops after printing the plan.
2. Checks, and only these files (prose such as a README is never read):
   - `composer.json`: every `require` entry must match `allowed-packages`. `php`, `ext-*`, `lib-*` and `composer-*` platform entries are ignored; `require-dev` is not checked;
   - `composer.lock` (when present): every runtime `packages` entry must match, so a transitive dependency outside the allowlist fails; `packages-dev` is not checked;
   - every `*.php` file under `source-directories`: a `use` import (also `use function`, `use const` and group use) or a fully qualified name with a leading backslash must be in a namespace that is the library's own (`autoload` and `autoload-dev` `psr-4`/`psr-0` of its `composer.json`), provided by PHP itself, or declared by the `autoload` of an allowed package in `composer.lock`. There is no second list: the namespaces of the allowed packages come from the lock. Without a `composer.lock`, an allowed package is recognised by its vendor only: the first segment of the namespace equals the vendor of an `allowed-packages` entry whose vendor is not a wildcard. Names with no namespace separator are global (`\DateTime`, `strlen`) and are never checked. A PHP file is read as code only, by a small tokenizer: inline HTML outside `<?php ... ?>`, single- and double-quoted strings (with escapes), heredoc and nowdoc (the closing identifier may be indented) and `//`, `#` and `/* */` comments are skipped, so a namespace-looking text or a regex literal such as `'/[\x00-\x20]+/'` is never a name. `#[` opens an attribute, which is code: its names count. An unterminated string or heredoc runs to the end of the file; the scan stays linear.
3. Prints each hit as `file:line: reason` in the log, writes the same list to the job summary and fails when there is at least one hit.

Not checked: the binaries that Composer scripts, `bin/` and workflows call. Telling a tool of an allowed package from a shell builtin or a system command needs a shell parser, and a heuristic is noisy on every project.

Host APIs: classes of the host a library adapts (a CMS, a framework) are not Composer packages, so no allowed package declares their namespace and a `use Host\Api\Thing;` or `\Host\Api\Thing` is a hit. List those namespaces in `allowed-namespaces`; each entry is a namespace or a glob (`host_*` allows `host_privacy\Provider`) and allows itself and everything below it. An entry must start with a literal name: one that opens with a wildcard (`*`, `*\Api`) is refused, because it would allow every import and turn the check off. Names without a namespace separator (`\HostClass`, `host_function()`) are global and are never checked, so a host with global classes needs no entry.

Matching rules:

- An `allowed-packages` entry is a glob on the whole package name, ignoring case: `vendor/package` matches only that package, `vendor/*` every package of the vendor, `*/*` everything.
- A namespace matches an allowed prefix as itself or as a parent (`Psr\Log` allows `Psr\Log\LoggerInterface`), never a longer name (`Psr\LogExtra`).

Paths in the report are relative to `path`.

## What it deletes

Nothing. The component writes no file besides the job summary and the step outputs.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `path` | `.` | Directory of the package, relative to the checkout. |
| `allowed-packages` | empty (fails) | Globs of the Composer vendors and packages allowed at runtime (`vendor/*`, `vendor/package`), separated by commas or new lines. |
| `allowed-namespaces` | empty | Namespaces of a host API that is not a Composer package, for example the classes of a CMS or framework the library adapts: `Host\Api`, or a glob such as `host_*`, separated by commas or new lines. A name in one of them, or below it, is allowed in the PHP sources. It never widens the `composer.json` and `composer.lock` checks. |
| `source-directories` | `src, classes` | PHP source directories, relative to `path`. A missing one is skipped. |
| `dry-run` | `false` | Validate and print the plan only. |

## Outputs

| Output | Meaning |
| --- | --- |
| `violations` | Number of violations found (empty in a dry run). |
| `scanned-files` | Number of files read (empty in a dry run). |

## Variables and secrets

The action reads no variable and no secret. A caller that keeps the list in a variable passes it in `with:`, for example `allowed-packages: ${{ vars.PHP_OSS_PURITY_CHECK_ALLOWED_PACKAGES }}`.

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
          allowed-packages: |
            psr/*
            symfony/*
            <vendor>/ui
          # optional: namespaces of a host API that is not a Composer package
          allowed-namespaces: |
            host
            host_*
          source-directories: src, classes
```

A hit looks like this in the log and in the job summary:

```text
composer.json:8: require declares acme/dev-tools, which is not in the allowlist
composer.lock:412: packages locks acme/licensing, which is not in the allowlist
classes/Service.php:5: imports Acme\Core\Kernel, which is not in the allowlist (the library's own, PHP core or an allowed package)
```
