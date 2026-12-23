# php-library-check

Validates a PHP library (a Composer package) in a change: a dependency audit, the static checks and the tests, for one PHP version per call, and optionally the backward compatibility of its `@api` symbols, mutation testing of the changed lines (Infection) and a taint analysis (Psalm). Publishes nothing; the mutation and taint checks upload their reports as workflow artifacts.

A composite action, `php-library-check/action.yml`: it checks one PHP version in a job of the caller, on a checkout the caller made. Several PHP versions are a job matrix of the caller: run the static checks in one job (`static-checks`), the audit and the tests in every job (see "Example").

A library that follows the family pattern calls the reusable workflow [`php-library-ci`](#reusable-workflow-php-library-ci) instead: one workflow that composes this action with `php-oss-purity-check` and `github-release-tag-pending-check` into the whole CI pipeline of the library.

## What it does

1. Validates the inputs before anything else: `path` stays inside the checkout and holds a `composer.json`; each script input is a Composer script name; booleans are `true` or `false`; each `tool-cache-paths` item is a plain path inside `path`, other than `path` itself and `vendor`; `mutation-min-covered-msi` and each `mutation-paths` threshold are numbers from 0 to 100, each `mutation-paths` item is `<glob>=<msi>`, and `mutation-git-diff-base` is a plain git revision (a branch, tag or commit; `@` is allowed, `@{`, `..` and a leading `-` are not).
2. Plans the Composer commands and prints them. A dry run stops here, after the dry runs of the two actions below.
3. Sets up PHP and Composer and runs `composer install` in `path` through [`php-composer-setup`](../php-composer-setup/README.md), which restores the Composer download cache first. That cache is keyed by `composer.lock`, or without one by the SHA-256 of `composer.json` and the ISO week, so it renews when the requirements change and at least once a week. Without a `composer.lock`, Composer resolves the dependencies for the PHP version of the job, or for the `config.platform.php` of `composer.json` when it sets one. With `unset-platform-php: true`, that entry is removed first; with `dependency-versions: highest`, `composer update` runs in place of `composer install` (see "Highest dependency versions"); with `dependency-versions: lowest`, `composer update --prefer-lowest --prefer-stable` runs (see "Lowest dependency versions").
4. Audits the installed dependencies through [`php-composer-scan`](../php-composer-scan/README.md): an advisory whose severity is in `audit-blocking-severities` fails the job; lower severities and abandoned packages are warnings. There is no input to turn the audit off; an advisory that a project does not remediate goes to `config.audit.ignore` of its `composer.json`, with the reason.
5. With `expect-majors`, reads the installed versions (`composer show --format=json`) and fails the job when a named package is missing or at another major (or, with `<major>.<minor>`, another minor) version, before any check runs.
6. With `tool-cache-paths`, in the job of the static checks, builds the cache key from the installed dependencies and restores the caches of PHPStan, Rector and PHP-CS-Fixer with [`actions/cache`](https://github.com/actions/cache) (see "Tool caches").
7. With `bc-check`, compares the library with a baseline tag and reports the breaking changes of its `@api` symbols (see "Backward-compatibility check").
8. Runs the planned commands in `path`, in order; the first failure fails the job:
   - static checks (when `static-checks` is true): `composer validate --no-check-publish --no-check-lock` (plus `--strict` with `composer-validate-strict`), `composer dump-autoload --optimize --strict-psr`, then the Composer scripts `lint-script`, `phpstan-script`, `cs-fixer-script`, `rector-script` and `composer-scripts`, each skipped when empty;
   - tests: the Composer script `test-script`, skipped when empty.
9. With `mutation`, runs Infection on the lines changed since `mutation-git-diff-base` and gates the covered MSI, and the MSI of each `mutation-paths` group (see "Mutation testing").
10. With `taint`, runs the Psalm taint analysis and fails on a taint flow (see "Taint analysis").

The tools themselves (PHPStan, PHP-CS-Fixer, Rector, PHPUnit) come from the library's own `require-dev` and configuration: the component calls the library's Composer scripts. The commands run without a shell, as argument lists, so an input cannot add a command.

## What it deletes

Nothing. The component publishes nothing and commits nothing. `composer install` writes `vendor/` in the checkout of the job, which ends with the job. With `unset-platform-php: true` it rewrites `composer.json` there without `config.platform.php`, and `composer update` (`dependency-versions: highest` or `lowest`) writes `composer.lock` there; both changes end with the job. With `tool-cache-paths`, the cache step replaces those paths in the checkout with the restored entry, and saves a new cache entry in the calling repository at the end of a successful job. With `composer-auth`, `php-composer-setup` writes the global Composer `auth.json` of the runner, outside the checkout. With `mutation` or `taint`, when the library has no Infection (or Psalm) configuration, a temporary one (`.php-library-check-infection.json5`, `.php-library-check-psalm.xml`) is written next to `composer.json` and removed after the run (with `taint`, also when the library's Psalm configuration sets `reportInfo` off: see "Taint analysis"); the PHARs and the reports live under `RUNNER_TEMP`, and the reports are uploaded as the workflow artifacts `php-library-check-mutation` and `php-library-check-taint` of the run (an artifact of the same name in the same run is replaced).

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `php-version` | — | PHP version of this job. |
| `static-checks` | `true` | Run the static checks in this job. |
| `path` | `.` | Directory of the library (the one that holds `composer.json`). |
| `php-extensions` | `mbstring, xml, curl, intl` | PHP extensions, separated by commas. |
| `composer-validate` | `true` | Run `composer validate --no-check-publish --no-check-lock`. |
| `composer-validate-strict` | `false` | Add `--strict`: warnings fail too. |
| `strict-psr` | `true` | Run `composer dump-autoload --optimize --strict-psr`: a class outside its PSR-4 path fails. |
| `lint-script` | empty | Composer script of the PHP syntax lint. |
| `phpstan-script` | `check:stan` | Composer script that runs PHPStan. |
| `cs-fixer-script` | `check:style` | Composer script that runs PHP-CS-Fixer without fixing. |
| `rector-script` | `check:rector` | Composer script that runs Rector in dry-run mode. |
| `composer-scripts` | empty | More Composer scripts, static checks too, separated by commas or new lines. |
| `test-script` | `test` | Composer script that runs the tests, in every job. |
| `dependency-versions` | `locked` | `locked` runs `composer install` (from `composer.lock` when there is one); `highest` runs `composer update`; `lowest` runs `composer update --prefer-lowest --prefer-stable`. Both ignore `composer.lock`. |
| `update-with` | empty | Temporary version constraints for `highest` or `lowest`, `<vendor>/<package>:<constraint>`, separated by commas or new lines (for example `symfony/console:~8.1.0`). Each item becomes a `--with` argument of `composer update`, so a job can stay on an older minor; `composer.json` is not edited. A constraint is one token without spaces or commas. An error with `dependency-versions: locked`. |
| `unset-platform-php` | `false` | Remove `config.platform.php` from `composer.json` before the install, so that the PHP version of the job constrains the resolution. |
| `expect-majors` | empty | Installed packages and their version, `<vendor>/<package>:<major>` or `<vendor>/<package>:<major>.<minor>`, separated by commas or new lines. With a minor, the installed version must have that major and that minor (`symfony/console:8.1` passes on 8.1.12, fails on 8.2.0 and on 7.4.x). A package that is missing or at another major (or minor) fails the job. |
| `tool-cache-paths` | empty | Cache directories or files of PHPStan, Rector and PHP-CS-Fixer, relative to `path`, separated by commas or new lines (for example `.cache`). Restored and saved in the job of the static checks only. Empty caches nothing (see "Tool caches"). |
| `audit-blocking-severities` | `critical` | Severities that fail the dependency audit, separated by commas: any of `critical`, `high`, `medium`, `low`. |
| `composer-auth` | empty | Composer credentials in the `COMPOSER_AUTH` JSON format, for private dependencies. |
| `bc-check` | `false` | Compare the library with a baseline tag and report the breaking changes of `@api` symbols (see "Backward-compatibility check"). The checkout needs the git tags. |
| `bc-baseline` | empty | Tag (or ref) to compare with. Empty reads the highest tag of the library by semantic version precedence from the git tags. Needs `bc-check: true`. |
| `bc-mode` | `auto` | `auto`, `report` or `block`. `auto` reports while the baseline tag is a pre-release and blocks while it is a stable release. Needs `bc-check: true` when not `auto`. |
| `bc-dev-dependencies` | `true` | Install the `require-dev` dependencies of each side for the BC check, so a class that extends a class of a development dependency (a conformance kit that extends PHPUnit's `TestCase`) is compared. `false` leaves them out, and roave lists such a class under Skipped without checking it. Needs `bc-check: true` when `false`. |
| `bc-extra-classmap` | `""` | Development dependencies that ship class stubs without autoload rules, one `vendor/package:path` per line (a path inside the package, relative, without `.` or `..`). The BC check copies those paths from the installed package into a path repository with a classmap over them, so roave locates the stubs on both sides and compares the classes that extend them. Needs `bc-check: true` and `bc-dev-dependencies: true`. |
| `mutation` | `false` | Run Infection on the lines changed since `mutation-git-diff-base`, with PCOV as the coverage driver (see "Mutation testing"). |
| `mutation-min-covered-msi` | `80` | Minimum covered MSI, in percent (0 to 100, at most two decimals), of the mutants of the changed lines. Needs `mutation: true` when not `80`. |
| `mutation-paths` | empty | Stricter thresholds for some paths: one `<glob>=<msi>` item per line, or separated by commas. The MSI of a group counts its uncovered mutants as not detected, unlike `mutation-min-covered-msi` (see "Mutation testing"). Needs `mutation: true`. |
| `mutation-git-diff-base` | empty | Git revision that Infection diffs against, such as `origin/main`; the checkout needs it (`fetch-depth: 0`). Empty: no diff, the check says so and passes. Needs `mutation: true`. |
| `taint` | `false` | Run the Psalm taint analysis; a taint flow fails the job (see "Taint analysis"). |
| `coverage` | `false` | Measure the line coverage with PHPUnit and PCOV, and fail below `coverage-floor` (see "Line coverage"). |
| `coverage-floor` | `0` | Lowest line coverage the library accepts, in percent (0 to 100, decimals allowed). `0` only reports. Needs `coverage: true` when not `0`. |
| `dry-run` | `false` | Validate and plan only. |

An empty script input skips its step; a script named by an input but missing from `composer.json` fails the job.

## Outputs

| Output | Meaning |
| --- | --- |
| `commands` | JSON array of the Composer commands planned after the install, in order. |
| `audit-command` | The dependency audit command, run or planned. |
| `install-command` | The `composer install` or `composer update` command, run or planned. |
| `platform-command` | The command that removes `config.platform.php`, run or planned; empty unless `unset-platform-php` is `true`. |
| `expect-majors` | JSON object of the expected version of each package of `expect-majors`: a number for a bare major (`8`), a string for major.minor (`"8.1"`); `{}` when empty. |
| `tool-cache-paths` | JSON array of the tool cache paths, relative to the checkout, restored and saved or planned; `[]` without a tool cache. |
| `bc-report` | Path of the markdown report of the `@api` BC check (also written to the job summary). Empty without `bc-check` and in a dry run. |
| `bc-baseline` | The baseline tag that the BC check compared with. Empty without `bc-check` and in a dry run. |
| `bc-mode` | `report` or `block`, the mode that the BC check ran in; `unknown` when the check failed before it resolved the mode. Written before the tool runs, so a failure of the tool still says the mode. Empty without `bc-check` and in a dry run. |
| `bc-breaks` | Number of `@api` breaking changes found. Empty without `bc-check` and in a dry run. |
| `bc-result` | `pass`, `break` or `error`, the result of the BC check. `error` means that the tool failed, so the check says nothing about breaks. Empty without `bc-check`, in a dry run, and when the action stopped before the check. |
| `mutation-result` | `pass`, `fail`, `no-diff`, `no-mutants` or `error`, the result of the mutation check. `no-mutants` passes: the diff changes PHP files under the source directories but Infection generated no mutant (see "Mutation testing"). Empty without `mutation` and in a dry run. |
| `mutation-covered-msi` | Covered MSI of the mutants of the changed lines, in percent. Empty without a covered mutant, without `mutation` and in a dry run. |
| `mutation-survivors` | Number of surviving (escaped) mutants. Empty without `mutation` and in a dry run. |
| `mutation-uncovered` | Number of uncovered mutants (changed lines that no test runs): not part of the covered MSI, counted as not detected by a `mutation-paths` group. Empty without `mutation` and in a dry run. |
| `taint-result` | `pass`, `fail` or `error`, the result of the taint analysis. Empty without `taint` and in a dry run. |
| `taint-flows` | Number of taint flows found. Empty without `taint` and in a dry run. |
| `coverage-result` | `pass`, `fail` or `error`, the result of the line coverage check; `error` means it measured nothing. Empty without `coverage` and in a dry run. |
| `coverage-percent` | Line coverage, in percent without trailing zeros. Empty when nothing was measured, without `coverage` and in a dry run. |
| `coverage-floor` | The floor the coverage was compared with, in percent. Empty when nothing was measured, without `coverage` and in a dry run. |
| `coverage-covered` | Number of covered lines. Empty when nothing was measured, without `coverage` and in a dry run. |
| `coverage-statements` | Number of measurable lines. Empty when nothing was measured, without `coverage` and in a dry run. |

## Variables and secrets

The action reads no variable and no secret by itself. The caller passes them in `with:`, one explicit line each:

| Name | Kind | Passed to |
| --- | --- | --- |
| `PHP_LIBRARY_CHECK_AUDIT_BLOCKING_SEVERITIES` | variable | `audit-blocking-severities` |
| `PHP_LIBRARY_CHECK_COMPOSER_AUTH` | secret | `composer-auth` |

## Permissions

The caller grants `contents: read` to the calling job. The component asks for nothing more. The cache steps use the runner's cache service, which needs no permission in `permissions:`.

## Example

Reference the component by its major tag `php-library-check-v1`. A fork and a caller outside the maintainer organization pin the full commit SHA of a release tag instead, with the tag as a comment (`@<sha40> # php-library-check-vX.Y.Z`). Find the SHA with `gh api repos/<owner>/actions/git/ref/tags/php-library-check-vX.Y.Z` (dereference an annotated tag).

```yaml
jobs:
  php-library-check:
    runs-on: ubuntu-24.04
    timeout-minutes: 20
    permissions:
      contents: read
    strategy:
      fail-fast: false
      matrix:
        php: ["8.3", "8.4", "8.5"]
    steps:
      - uses: actions/checkout@<sha40> # vX.Y.Z
        with:
          persist-credentials: false
      - uses: <owner>/actions/php-library-check@php-library-check-v1
        with:
          php-version: ${{ matrix.php }}
          static-checks: ${{ matrix.php == '8.3' }}
          composer-validate-strict: "true"
          composer-scripts: check:schemas
          composer-auth: ${{ secrets.PHP_LIBRARY_CHECK_COMPOSER_AUTH }}
```

### Highest dependency versions

A library that pins `config.platform.php` to its lowest supported PHP version resolves the same dependencies on every PHP version: a `^7.4 || ^8.1` constraint stays on 7.4 even in a PHP 8.4 job. A second job with `dependency-versions: highest` and `unset-platform-php: true` resolves for the PHP version of each job instead, and `expect-majors` fails the job when the resolution did not reach the major version under test, so the job cannot pass on the older major.

`unset-platform-php` lets the PHP version of the job constrain the resolution. Do not pass `--ignore-platform-req=php` for this: it admits packages that the PHP version of the job cannot run (a package that requires PHP 8.4 installs on PHP 8.3, and `composer check-platform-reqs` then fails).

List only the PHP versions on which the expected major version can install: a job on a PHP version that the new major does not support resolves the older major and fails `expect-majors`, as it should.

```yaml
jobs:
  php-library-check-highest:
    runs-on: ubuntu-24.04
    timeout-minutes: 20
    permissions:
      contents: read
    strategy:
      fail-fast: false
      matrix:
        php: ["8.4", "8.5"]
    steps:
      - uses: actions/checkout@<sha40> # vX.Y.Z
        with:
          persist-credentials: false
      - uses: <owner>/actions/php-library-check@php-library-check-v1
        with:
          php-version: ${{ matrix.php }}
          # The static checks already run in the locked job.
          static-checks: "false"
          dependency-versions: highest
          unset-platform-php: "true"
          expect-majors: |
            symfony/console:8
            symfony/http-kernel:8
```

#### Pinning the previous minor

A package can keep an older minor supported upstream while a newer minor is already the highest one. `update-with` passes temporary constraints to `composer update` as `--with` arguments (`composer.json` is not edited), and `expect-majors` with a minor proves what Composer resolved. A second job pins the previous minor:

```yaml
          dependency-versions: highest
          unset-platform-php: "true"
          update-with: |
            symfony/dependency-injection:~8.1.0
            symfony/http-kernel:~8.1.0
          expect-majors: |
            symfony/dependency-injection:8.1
            symfony/http-kernel:8.1
```

The plain `highest` job above then proves the newest minor: list `:8.2`-style items there once 8.2 is the newest. The pinned job keeps the older minor of the range tested while upstream still supports it. `update-with` needs `dependency-versions: highest` or `lowest`; a package appears once.

### Lowest dependency versions

A library that declares `^7.0 || ^8.0` for a package should work with the oldest release that its constraint allows, not only with the newest one. A job with `dependency-versions: lowest` runs `composer update --prefer-lowest --prefer-stable`: the lowest stable version of every dependency that the constraints allow, then the library's own static checks and tests against it. A constraint that is wider than what the code supports then fails in the job, not in a user's project.

- `lowest` never installs from `composer.lock`: `composer update` ignores the versions that the lock holds. Do not confuse it with `locked`, which without a `composer.lock` resolves the highest versions.
- `--prefer-stable` keeps the result on stable releases when a constraint admits a dev or pre-release version.
- `unset-platform-php` works as with `highest`: set it to `true` when `config.platform.php` pins the lowest supported PHP, so that the PHP version of the job constrains the resolution.
- `expect-majors` is optional here. The check is the same in every mode (the installed major version of each named package must match) and it runs in a `lowest` job too, so a library can pin the major that its lower bound must resolve to (for example `symfony/console:7` for a `^7.0 || ^8.0` constraint, to prove the job tested the old major). Leave it empty when the lowest bound spans no major boundary you want to prove.
- Run the static checks in the `locked` job (`static-checks: "false"` in the `lowest` job), as in the `highest` example.

```yaml
jobs:
  php-library-check-lowest:
    runs-on: ubuntu-24.04
    timeout-minutes: 20
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@<sha40> # vX.Y.Z
        with:
          persist-credentials: false
      - uses: <owner>/actions/php-library-check@php-library-check-v1
        with:
          php-version: "8.3"
          # The static checks already run in the locked job.
          static-checks: "false"
          dependency-versions: lowest
          unset-platform-php: "true"
```

### Backward-compatibility check

`bc-check: true` runs [`roave/backward-compatibility-check`](https://github.com/Roave/BackwardCompatibilityCheck) between a baseline tag and `HEAD`, and keeps only the breaks of public symbols that the library tagged `@api`.

- **Checkout.** The check reads the git tags: check out with `fetch-depth: 0` (or fetch the tags). With no semantic version tag (`vX.Y.Z`, `vX.Y.Z-rc.N`) the job fails and says so. The library must be at the root of its repository (`path` is `.`).
- **Baseline.** `bc-baseline` empty means the latest published tag of the library, read from the git tags at run time: no version is written in the component. When the highest MAJOR among the tags has a stable release, the baseline is the **highest stable tag of that MAJOR**: with `v2.0.0` and `v2.1.0-rc.1` the baseline is `v2.0.0`, because the stable release carries the support promise. When the highest MAJOR has no stable release yet, the baseline is the **highest tag by semantic version precedence**, a pre-release sorting below its release: a library with `v1.15.0` and `v2.0.0-rc.6` compares with `v2.0.0-rc.6` (the MAJOR under development), not with `v1.15.0`. The mode follows that tag (see "Mode"). An explicit `bc-baseline` (a tag, or any ref of the checkout) overrides it.
- **Mode.** `bc-mode: auto` derives the mode from the baseline. While the baseline tag is a pre-release (`v2.0.0-rc.6` before `v2.0.0` exists), the check runs in report mode: it runs, writes the report and never fails the job because of a break. Once the baseline tag is a stable release (`v2.0.0` and later), it blocks: any `@api` break fails the job. `bc-mode: report` or `block` forces a mode. A failure of the tool itself (the install, a missing tag, an unreadable baseline, roave exiting with an unexpected status) fails the job in both modes and prints an error, so report mode never hides an error as a success. Such a failure is not a break: `bc-result` is `error` instead of `break`, and the annotation and the report say "tool error". There is no `continue-on-error` in the component.
- **Only `@api`.** Roave reports every public change and already skips `@internal` symbols. The component then keeps only the lines about a class, interface, trait or enum whose docblock, in the baseline sources, has an `@api` tag. A change to an untagged class gives no line. A line that names no class is kept and marked `(class not identified)`, because it cannot be proven outside `@api`.
- **Roave.** Installed with `composer require` in a temporary project under `RUNNER_TEMP`, never in the `vendor/` of the library, at a constraint (`~8.19.0`) that runs on PHP 8.3, 8.4 and 8.5. The step needs the PHP and Composer that the action sets up. That series requires `azjezz/psl` 4.x, which Composer blocks because of advisory `PKSA-m8t6-hj2n-hhkz` (temporary files readable by other local users; the fixed releases need PHP 8.4), so the temporary project lists that advisory, and only that one, in `config.audit.ignore`: the check runs on a single-user, ephemeral runner and only reads source code.
- **Development dependencies.** roave compares each side from a composer install of that side. With `bc-dev-dependencies: true` (the default) the install includes `require-dev` (`--install-development-dependencies`), so a public class that extends a class of a development dependency is checked: a conformance kit that extends PHPUnit's `TestCase` has its hooks compared like any other `@api` class. Without them roave cannot locate the parent class, lists every such class under Skipped (`could not be found in the located source`) and checks none of its members. Set `false` only when a development dependency cannot be installed in the job. roave does not report an abstract method added to an abstract class; a kit that gains a hook says so in its own changelog.
- **Stubs without autoload rules.** A stubs package that only PHPStan scans (the stubs of a host platform, such as `michaelmeneses/moodle-stubs`) declares no autoload rules, so roave cannot locate a host class that the library extends and lists the subclass under Skipped even with `require-dev`. `bc-extra-classmap` names the package and the paths that hold those classes. Before roave runs, the action copies the paths from the `vendor/` directory of the job's install into a package of its own (same name and version, `autoload.classmap` over the paths) and gives roave's Composer installs a Composer home whose `config.json` adds it as a path repository. The runner's download cache is kept, and the global `auth.json` is linked into that home, not copied. Both sides use the version installed for the head: a side that resolves its dependencies without a lock file, as a library does, and whose constraint accepts that version installs the copy. The copy is not canonical, so a side whose constraint does not accept it, or that has a committed `composer.lock`, installs the package from the other repositories, and its subclasses stay Skipped there. A path inside a named directory that is a link is refused. Composer itself names the global home (`composer config --global home`, so an XDG home works too). Name only the paths that hold the classes the library extends and their parents: a copy of a large tree slows both installs.
- **Report.** The filtered markdown report is written to the job summary and to a file whose path is the `bc-report` output; `bc-baseline`, `bc-mode` and `bc-breaks` give the resolved tag, the mode and the number of breaks. A dry run only prints the plan.

A library attaches the report to its Release PR in two ways. The run summary of the job is on the checks of the Release PR (the PR runs the library's CI workflow). A caller that also wants a comment posts the report from its own workflow, with `pull-requests: write` on that job; the component itself asks for `contents: read` only:

```yaml
jobs:
  php-library-check-bc:
    runs-on: ubuntu-24.04
    timeout-minutes: 20
    permissions:
      contents: read
      pull-requests: write # Post the BC report as a comment on the pull request.
    steps:
      - uses: actions/checkout@<sha40> # vX.Y.Z
        with:
          persist-credentials: false
          fetch-depth: 0
      - id: library
        uses: <owner>/actions/php-library-check@php-library-check-v1
        with:
          php-version: "8.3"
          static-checks: "false"
          test-script: ""
          bc-check: "true"
      - if: ${{ always() && steps.library.outputs.bc-report != '' && github.event_name == 'pull_request' }}
        env:
          GH_TOKEN: ${{ github.token }}
          REPORT: ${{ steps.library.outputs.bc-report }}
          PR_URL: ${{ github.event.pull_request.html_url }}
        run: gh pr comment "$PR_URL" --body-file "$REPORT"
```

Whether this job is part of a required aggregator is the caller's choice. In report mode it never fails on a break, so it can be required at any time; a caller that wants to keep it out of the aggregator until the baseline tag is a stable release leaves it out of that list.

### Mutation testing

`mutation: true` runs [Infection](https://infection.github.io/) on the lines that changed since `mutation-git-diff-base` (`--git-diff-lines --git-diff-base=<base>`), so a pull request mutates only its own lines: minutes, not hours. A mutant that the tests do not detect (an escaped mutant) shows a line whose behaviour no test protects.

- **Tool.** Infection `0.35.15` runs from the PHAR of its GitHub release, downloaded under `RUNNER_TEMP` and checked against a SHA-256 written in `scripts/mutation.py` (the version and the checksum change together, in a release of this component). It needs PHP 8.3 or later. The step sets up PCOV as the coverage driver; the tests run with the library's own PHPUnit.
- **Configuration.** The library's own `infection.json5`, `infection.json` or their `.dist` variants is used when present. Otherwise a temporary configuration lists the `psr-4`, `psr-0` and `classmap` directories of `composer.json` as the sources.
- **Diff base.** The checkout needs the base revision: check out with `fetch-depth: 0`. An empty `mutation-git-diff-base` (a push, not a pull request) runs nothing: the check reports "no diff", `mutation-result` is `no-diff`, and the job passes. A diff that changes no `*.php` file under the source directories of Infection passes too (`mutation-result: pass`). A diff that changes such a file but for which Infection generates no mutant at all (only comments or declarations changed, or the library's Infection configuration removed every mutant) passes with `mutation-result: no-mutants` and a warning annotation that names the files. With the expression of the examples (`github.base_ref`), only `pull_request` events get a base: `github.base_ref` is empty for `push` and `merge_group` events, so the mutation check of those runs (and the `mutation` job of `php-library-ci`) reports `no-diff` and passes. The pull request gates the mutants; a merge queue does not run them again.
- **Gate.** The covered MSI of all the changed lines (detected mutants over covered mutants: killed, killed by static analysis, timed out, errored and syntax-error mutants count as detected) must reach `mutation-min-covered-msi` (default `80`), passed to Infection as `--min-covered-msi`. Each `mutation-paths` group is gated on its MSI instead (see "Per-path thresholds").
- **Uncovered lines.** Infection runs with `--with-uncovered`, so a change that adds code that no test runs still gets its mutants: their number is in the job summary and the `mutation-uncovered` output. They are not part of the covered MSI of the global gate, so a change whose only mutants are uncovered passes it (the coverage of the tests is the library's own check). A `mutation-paths` group counts them as not detected.
- **Coverage driver.** The step sets up PCOV. Infection `0.35.15` sets `pcov.directory` for its initial test run to the longest common base path of its source directories when PHP leaves it unset, so a source directory other than `src/` is covered too. The check adds no PHP option for it; a `pcov.directory` set in the PHP configuration of the runner turns that off, and code outside it then counts as uncovered.
- **Per-path thresholds.** `mutation-paths` sets a stricter (or looser) threshold for the mutants of some files, one `<glob>=<msi>` item per line (commas also separate items). The glob is relative to `path` and matched with `fnmatch` against the path of the mutated file, where `*` also matches `/`; `<msi>` is a number from 0 to 100. The MSI of the mutants of the matching files must reach that threshold, besides the global one. That is Infection's MSI, detected mutants over all mutants, uncovered ones included, not the covered MSI: a new file without a test under `src/Security/` has no covered mutant but an MSI of 0, so it fails a `src/Security/*=95` group instead of passing it. A glob that matches no mutant passes, but a glob that matches no `*.php` file under the source directories of Infection is an error (`mutation-result` is `error`): a typo, a moved directory or a pattern of files that Infection never mutates (`tests/*`, `composer.json`) would otherwise never apply its threshold. The source directories are the `source.directories` of the library's Infection configuration (read as JSON5: comments, trailing commas, unquoted keys and single-quoted strings; an unreadable configuration or one without that list is an error), or else the autoload directories of `composer.json`; `vendor` and `.git` of the library root never count. A glob is a relative path pattern without `..`, spaces or `=`, and may appear only once.

  ```yaml
  mutation-paths: |
    src/Security/*=95
    src/Crypto/*.php=100
  ```

- **Configuration exclusions.** The library's Infection configuration decides which mutants exist at all: `source.excludes`, `ignoreSourceCodeByRegex`, the `mutators` it enables or disables, and the `ignore` and `ignoreSourceCodeByRegex` lists of each mutator. A mutant that it removes is never generated, so it is neither killed nor escaped nor uncovered, and it is outside every gate, `mutation-paths` groups included. Review a change to those settings as you would a suppression, with the reason next to it; a change that removes every mutant of the changed files shows as `no-mutants`.
- **Report.** The job summary has one row per gate (its metric, covered MSI or MSI, its mutants, escaped and uncovered ones and its score), the first surviving mutants (`file:line` and mutator) and the number of uncovered mutants; the Infection text log (with the diff of each survivor) and JSON log, `survivors.txt` and `infection.json` and nothing else, are uploaded as the artifact `php-library-check-mutation`, also when the gate fails. Those logs are not masked: they hold the diff of each mutant and the output and failure messages of the tests that ran it, so a library must never print a secret in its tests (a secret in the job would end up in the artifact). Infection also annotates the escaped mutants on GitHub. The summary that the check echoes to the log comes from the logs of Infection, so it is printed between `::stop-commands::` and its random token: no line of it runs as a workflow command, and each annotation message of the check is escaped to one line.

### Taint analysis

`taint: true` runs [Psalm](https://psalm.dev/docs/security_analysis/) with `--taint-analysis`: untrusted input (request parameters, cookies, headers, environment) that reaches a sink (SQL, HTML output, headers, file paths, shell commands, `unserialize` and the other Psalm sinks) without escaping. PHPStan does not model these flows.

- **Tool.** Psalm `7.29.0` runs from the PHAR of its GitHub release, downloaded under `RUNNER_TEMP` and checked against a SHA-256 written in `scripts/taint.py`. It needs PHP 8.3 or later and the installed dependencies of the library.
- **Configuration.** The library's own `psalm.xml`, `psalm.xml.dist` or `psalm.dist.xml` (the first that exists, in that order, as Psalm looks for them) is used when present (with its taint annotations, stubs and suppressions), but never its `errorBaseline`: Psalm runs with `--ignore-baseline`, so a baseline cannot hide a taint flow. That file is parsed first, and a DOCTYPE or an entity declaration in it is an error (`taint-result: error`). When its root sets `reportInfo` to anything other than `true` (Psalm drops every info-level issue then, a `Tainted*` issue set to `errorLevel="info"` included), Psalm runs with a temporary copy that sets `reportInfo="true"`, `.php-library-check-psalm.xml` next to the original so that its relative paths resolve, removed after the run. Otherwise a temporary configuration lists the autoload directories of `composer.json` as project files.
- **Gate.** Any issue whose type starts with `Tainted` (`TaintedSql`, `TaintedHtml`, `TaintedShell`, ...) fails the job, with an error annotation at its sink, at any level: a `Tainted*` issue that the library's configuration sets to `errorLevel="info"` still fails it, even with `reportInfo="false"` (see "Configuration"). Other issues that Psalm prints in that mode (types, undefined symbols) at the level error or warning are counted in the summary and never fail the job. A failure of Psalm itself fails the job with `taint-result: error`: an exit status other than 0 and 2, no readable SARIF report, a report whose `runs` array is empty, or the exit status 2 (issues found) with no issue in the report. Only an explicit opt-out in the library keeps a flow out of the report, so state the reason next to it (for a false positive): `errorLevel="suppress"` for that issue in the library's own Psalm configuration, a `@psalm-suppress` annotation, or a file or directory that the configuration excludes from the analysis, by `<projectFiles><ignoreFiles>` (or by leaving it out of `<projectFiles>`) or by `<taintAnalysis><ignoreFiles>`. A flow inside an excluded file is never reported, so review those exclusions as you would a suppression.
- **Report.** The job summary lists the flows; the SARIF report, with the path of each flow from source to sink, is uploaded as the artifact `php-library-check-taint` (only `psalm-taint.sarif`). The summary echoed to the log, built from the messages of Psalm, is printed with the workflow commands stopped (`::stop-commands::` with a random token), and each annotation message is escaped to one line.

```yaml
      - uses: actions/checkout@<sha40> # vX.Y.Z
        with:
          persist-credentials: false
          fetch-depth: 0
      - uses: <owner>/actions/php-library-check@php-library-check-v1
        with:
          php-version: "8.3"
          static-checks: "false"
          test-script: ""
          mutation: "true"
          mutation-git-diff-base: ${{ github.base_ref != '' && format('origin/{0}', github.base_ref) || '' }}
          mutation-paths: |
            src/Security/*=95
          taint: "true"
```

The job that runs this step needs `contents: read` only: uploading a workflow artifact needs no extra permission.

### Line coverage

`coverage: true` measures how much of the library its own test suite runs, and `coverage-floor` turns that measurement into a gate: a ratchet that fails as soon as the coverage drops below the declared value.

- **Tool.** The PHPUnit of the library, `vendor/bin/phpunit`, run once with `--coverage-clover`. PCOV is the coverage driver: the action sets up PHP with `coverage: pcov` whenever `coverage` or `mutation` is `true`, so Xdebug is not needed. PHPUnit finds its own configuration (`phpunit.xml`, then `phpunit.xml.dist`); the Clover report is written under `RUNNER_TEMP`, never inside the checkout.
- **What is measured.** Lines (`statements` and `coveredstatements` of the Clover report), the project total when PHPUnit writes one, otherwise the sum of the files. The library needs a `<source>` section in its PHPUnit configuration, or PHPUnit measures nothing. A suite split over several configuration files measures only the default one here: the job runs the suite once, by design, so the floor is the value of that one run.
- **Gate.** `coverage-floor` is a percentage from 0 to 100, decimals allowed; the job fails when the measured coverage is below it, and passes at exactly the floor. `0` only reports, so a library can publish its coverage in the job summary before it declares a floor. Raise the floor to the measured value when it goes up, and the gate keeps it there.
- **Fails closed.** A run that measures nothing fails with `coverage-result: error`: no `vendor/bin/phpunit`, a suite that fails, a report that was not written, a report that is not well-formed Clover, a report with no line metric, and a report whose statement count is zero. A DOCTYPE or an entity declaration in the report is refused instead of expanded.
- **Report.** The job summary gives the covered lines, the total and the percentage, and says whether it met the floor. The percentage is also a step output (`coverage-percent`).

Give the measuring job `test-script: ""` so that the suite runs once, inside the coverage step, instead of once before it and once again for the report:

```yaml
      - uses: actions/checkout@<sha40> # vX.Y.Z
        with:
          persist-credentials: false
      - uses: <owner>/actions/php-library-check@php-library-check-v1
        with:
          php-version: "8.3"
          static-checks: "false"
          test-script: ""
          coverage: "true"
          coverage-floor: "87.5"
```

### Tool caches

PHPStan, Rector and PHP-CS-Fixer keep a cache of their results and skip the files that did not change. On a fresh runner that cache is empty, so each run analyses the whole library. `tool-cache-paths` keeps it between runs. It is off by default: a caller that does not pass it gets no cache step and the same job as before.

Point each tool at a cache path inside the library, then pass those paths. For example, one `.cache/` directory at the library root:

- PHPStan: `parameters.tmpDir: %currentWorkingDirectory%/.cache/phpstan` in its `.neon` configuration (it holds the result cache);
- Rector: `->withCache(__DIR__ . '/.cache/rector')` in its configuration;
- PHP-CS-Fixer: `->setCacheFile(__DIR__ . '/.cache/php-cs-fixer.cache')` in its configuration, or `--cache-file` in the Composer script.

```yaml
      - uses: <owner>/actions/php-library-check@php-library-check-v1
        with:
          php-version: ${{ matrix.php }}
          static-checks: ${{ matrix.php == '8.3' }}
          tool-cache-paths: .cache
```

- The cache steps run only in the job of the static checks (`static-checks: true`), after the install and the audit, before the checks. A dry run only prints the paths and the key, with a placeholder for the dependencies part, which is known only after the install.
- The key is `php-library-check-tools-<runner OS>-php<version>-<dependency-versions>-<hash of path>-<hash of the Composer and tool files>-<hash of the installed dependencies>-<commit>`:
  - the Composer and tool files are those at the library root: `composer.json`, `composer.lock`, `*.neon`, `*.neon.dist`, `*rector*.php`, `*php-cs-fixer*.php`, `.php_cs` and `.php_cs.dist`;
  - the installed dependencies are the name, version and source reference of each package in `vendor/composer/installed.json` (in the vendor directory that Composer reports), read after `composer install` or `composer update`. The key therefore follows what Composer resolved: with `dependency-versions: locked` and a committed `composer.lock`, with `locked` without one (Composer resolves afresh on every run), and with `highest` or `lowest`.
- The one restore key falls back to the latest entry with every part but the commit. A change to `composer.json`, `composer.lock`, a tool configuration or any installed dependency version starts from an empty cache: not every tool checks its cache against the installed dependencies.
- When the installed dependencies cannot be read, the job prints a warning and runs without the tool cache; it never falls back to a key without them.
- Only the files at the library root are hashed. A file that a configuration includes from a subdirectory (for example a PHPStan bootstrap or stub file) is not part of the key: PHPStan checks those files against its own result cache. Each tool checks its cache against the source files, so an older entry costs only the files that changed.
- The key ends with the commit, so every successful job saves a new entry; GitHub evicts the least recently used entries when the repository reaches its cache quota. `actions/cache` saves only when the job succeeds: a failing check saves nothing.
- A pull request restores entries of its own branch and of the base branch, and saves to its own branch; it cannot change the entries that `main` restores.
- Do not pass `tool-cache-paths` in a workflow that publishes or releases: a restored cache must never feed a release.

A pull request from a fork gets no secrets: a library with private dependencies cannot be installed there.

## Reusable workflow php-library-ci

`.github/workflows/php-library-ci.yml` is the CI pipeline of one PHP library, for its pull requests and pushes. It is the one named exception to "a check is a composite action only" (see `AGENTS.md`): a family CI pipeline workflow. It is thin. It only composes composite actions of this repository, so that a library calls one workflow instead of copying the same jobs:

- [`php-library-check`](README.md) for the checks, the lowest and highest dependency versions and, through its `bc-check`, `mutation` and `taint` inputs, the `@api` backward-compatibility report, the mutation testing of the changed lines and the taint analysis;
- [`php-oss-purity-check`](../php-oss-purity-check/README.md) for the allowlist of runtime packages and imported namespaces;
- [`github-release-tag-pending-check`](../github-release-tag-pending-check/README.md) for the pending-release guard;
- [`php-library-ci-check`](../php-library-ci-check/README.md) for the two small decisions of the workflow, the plan of the PHP version matrix and the `ci-required` gate, so that no logic is inline shell and both have unit tests.

The workflow has no folder of its own: it is versioned and released with `php-library-check`, so a caller references it with the tags of this component (`php-library-check-vX.Y.Z`, or the major tag `php-library-check-v1`), as in the example below. Each input is validated by the action that receives it.

### Jobs

| Job | Runs | What it does |
| --- | --- | --- |
| `plan` | always | `php-library-ci-check` in `plan` mode: checks the JSON lists of PHP versions and that `static-checks-php` is in the matrix; prints the lists the matrix jobs read. |
| `checks` | not a docs-only pull request | One job per PHP version: install, audit, `expect-majors`, tests; the static checks only on `static-checks-php`. |
| `lowest` | `lowest: true`, not a docs-only pull request | The lowest dependency versions, on the lowest PHP version of the matrix, with `expect-majors-lowest` checked when set; tests only. |
| `highest` | `full-matrix: true` (or `highest-full-matrix-only: false`), not a docs-only pull request | The highest dependency versions, one job per PHP version of `php-versions-highest` (default: the versions of `checks`), with `config.platform.php` unset, `update-with-highest` passed to `composer update` and `expect-majors-highest` (or, when empty, `expect-majors`) checked; tests only. |
| `changes` | always | `php-library-ci-check` in `changes` mode: `docs-only` is `true` on a pull request that changes only files that match `docs-only-paths`. Reads the git history only when `docs-only-paths` is set on a pull request. |
| `purity` | `purity: true` (default) | `php-oss-purity-check`, with `allowed-packages`, `allowed-imports` and `allowed-namespaces`. With `allowed-packages` empty it fails and says so; only `purity: false` skips it. With `purity-install: true` it resolves the dependencies first (`php-composer-setup` on `static-checks-php`), so the runtime packages of a library without a committed `composer.lock` are checked too. |
| `purity-red-fixture` | `purity: true` and `purity-red-fixture` set | The same purity check on a fixture package that must fail, then `php-library-ci-check` in `red-fixture` mode: the job passes only when the check failed with violations (exactly `purity-red-fixture-violations` when that is not 0). Proves that the gate still fails. |
| `mutation` | `mutation: true`, not a docs-only pull request | Infection on the lines that the pull request changes, against `origin/<base branch>`, on `static-checks-php` (see "Mutation testing"). On a push it reports "no diff" and passes. |
| `taint` | `taint: true`, not a docs-only pull request | The Psalm taint analysis on `static-checks-php`; a taint flow fails it (see "Taint analysis"). |
| `coverage` | `coverage: true`, not a docs-only pull request | The line coverage of the library, measured once on `coverage-php` (default `static-checks-php`) with PCOV; below `coverage-floor` it fails (see "Line coverage"). Part of `ci-required`. |
| `bc-report` | `bc-check: true` | The `@api` backward-compatibility report, written to the run summary of the job. Part of `ci-required` only in `block` mode. |
| `release-tag-pending` | `release-tag-guard: true` on a `pull_request` | Fails a pull request that changes a workflow file while a release is pending. |
| `ci-required` | always | The aggregator (`php-library-ci-check` in `gate` mode): the required check of the caller. |

`ci-required` needs `plan`, `changes`, `checks`, `lowest`, `highest`, `purity`, `purity-red-fixture`, `mutation`, `taint`, `coverage`, `bc-report` and `release-tag-pending`. It fails when a needed job failed or was cancelled, and when a job was skipped although its input enables it. A job that an input disables (`lowest: false`, no `full-matrix` with `highest-full-matrix-only: true`, `purity: false`, an empty `purity-red-fixture`, no `mutation`, no `taint`, no `coverage`, `release-tag-guard: false` or a push) is accepted as skipped; so are `checks`, `lowest`, `highest`, `mutation`, `taint` and `coverage` on a pull request that `changes` reported as docs-only, and only then (if `changes` fails or stays empty, they count as enabled). A skipped `purity` is accepted only with `purity: false`: an empty `allowed-packages` does not skip it, they fail it.

`bc-report` counts only in `block` mode: an explicit `bc-mode: block`, or `auto` once the baseline is a stable release. In `report` mode the job keeps the old behaviour, a report that never fails the required check, even when the tool itself fails; the job is still red in the run, so the failure stays visible. The mode comes from the `bc-mode` output of the job, which the check writes before it runs the tool and sets to `unknown` when it failed before resolving it, so a tool failure in `auto` mode against a stable baseline keeps the gate closed instead of opening it. `ci-required` names the two cases apart: a break fails it as a job that did not succeed, and a tool failure as "a tool error, not a finding" (a warning in `report` mode). A failed job makes the whole workflow fail in the caller, so a caller with a gate of its own over `needs` reads the `bc-result` output to say which case it was. The caller puts `ci-required` in its branch protection or ruleset; it needs no second required check for the coverage or the BC gate.

### The two-level matrix

| Level | When the caller uses it | Jobs |
| --- | --- | --- |
| Pull request | default, `full-matrix: false` | `checks` on `php-versions` (default `["8.3","8.4"]`: the standard cell and the frontier) plus `lowest`. |
| Full | the Release PR and a schedule, `full-matrix: true` | `checks` on `php-versions-full` (for example `["8.3","8.4","8.5"]`) plus `lowest` plus `highest`. |

The workflow never reads the event to choose the level: the caller sets `full-matrix` (for example `${{ startsWith(github.head_ref, 'release-please--') || github.event_name == 'schedule' }}`). A library that must not pay for the full matrix on every pull request keeps the default; a library with a schedule sets it there.

### Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `runner` | `ubuntu-24.04` | Runner label of every job. |
| `path` | `.` | Directory of the library, relative to the checkout. |
| `php-versions` | `["8.3","8.4"]` | JSON array of the PHP versions of the pull request matrix. |
| `php-versions-full` | `["8.3","8.4","8.5"]` | JSON array of the PHP versions of the full matrix (`full-matrix: true`); replaces `php-versions` in `checks`. |
| `php-versions-highest` | empty | JSON array of the PHP versions of `highest`. Empty uses the versions of `checks`. List only the versions on which the major in `expect-majors` can install (see "Highest dependency versions"). |
| `static-checks-php` | `8.3` | The one PHP version that runs the static checks. It must be in the matrix of `checks`. |
| `php-extensions` | `mbstring, xml, curl, intl` | PHP extensions, separated by commas. |
| `lowest` | `true` | Run the `lowest` job. |
| `full-matrix` | `false` | Run the full matrix and the `highest` job. |
| `highest-full-matrix-only` | `true` | Run `highest` only with `full-matrix: true`. Set `false` to run it on every run, pull requests included. |
| `composer-scripts` | empty | More Composer scripts after the static checks. |
| `test-script` | `test` | Composer script that runs the tests, in every job. |
| `expect-majors` | empty | Installed packages and their version, checked in `checks`, and in `highest` while `expect-majors-highest` is empty (not in `lowest`: its lower bounds resolve older majors on purpose). |
| `expect-majors-highest` | empty | The same format, checked in `highest` only. Set, it replaces `expect-majors` there, so `checks` (which keeps the platform pin) never reads a version only the highest resolution reaches. |
| `expect-majors-lowest` | empty | The same format, checked in `lowest` only, to prove the major that the lower bounds resolve. |
| `update-with-highest` | empty | Temporary constraints for `highest`, as the action's `update-with` (`<vendor>/<package>:<constraint>`), passed to `composer update` without editing `composer.json`. |
| `tool-cache-paths` | empty | Cache paths of the static check tools (see "Tool caches"). |
| `purity` | `true` | Run the `purity` job. With `true`, `allowed-packages` must be set, otherwise the job fails with a message that says so. Set `false` to opt out on purpose. |
| `allowed-packages` | empty | Globs of the vendors and packages the library may depend on at runtime (`php-oss-purity-check`). Required while `purity` is `true`. |
| `allowed-imports` | empty | Globs of the Composer packages whose namespaces the PHP sources may import (`psr/log`, `vendor/*`), as in `php-oss-purity-check`; should match the direct `require` of `composer.json`. Set, `purity` and `purity-red-fixture` fail a source name of a package that is not in `allowed-imports`, in `allowed-packages` and in the direct `require`, so the transitive packages stay allowed at runtime without being importable. Never widens `allowed-packages`. Empty keeps every allowed package importable. |
| `allowed-namespaces` | empty | Namespaces of a host API that is not a Composer package (`Host\Api`, or a glob such as `host_*`), allowed in the PHP sources by `purity` and `purity-red-fixture`. Never widens the `composer.json` and `composer.lock` checks. |
| `purity-install` | `false` | Resolve the dependencies with Composer before `purity` scans (locked versions, or the platform pin without a lock). Public dependencies only: `purity` never receives `composer-auth`. |
| `purity-red-fixture` | empty | Directory of a fixture package, relative to the checkout, that must fail the purity check with the same allowlist. Set, the `purity-red-fixture` job runs and `ci-required` needs it. |
| `purity-red-fixture-violations` | `0` | Exact number of violations the fixture must give; `0` accepts any number from 1. |
| `docs-only-paths` | empty | Glob patterns of documentation files, separated by commas or new lines (`docs/**`, `**/*.md`). A pull request that changes only matching files skips `checks`, `lowest`, `highest`, `mutation` and `taint`; `ci-required` still reports success. Empty: every pull request runs everything. |
| `source-directories` | `src, classes` | Directories that `purity` scans. |
| `bc-check` | `false` | Run `bc-report`. |
| `bc-baseline` | empty | Baseline tag of `bc-report`; empty reads the highest tag by semantic version precedence. |
| `bc-mode` | `auto` | `auto`, `report` or `block`, as in the action. |
| `bc-extra-classmap` | `""` | Stubs packages without autoload rules for the BC check, one `vendor/package:path` per line, as in the action. |
| `release-tag-guard` | `true` | Run `release-tag-pending` on a pull request. A library without a release-please manifest sets it `false`. |
| `release-manifest-file` | `.release-please-manifest.json` | Path of the release-please manifest, relative to the checkout root, for `release-tag-pending`. A library that keeps it elsewhere sets this instead of turning the guard off. |
| `release-config-file` | `release-please-config.json` | Path of the release-please configuration, relative to the checkout root, for `release-tag-pending`. |
| `audit-blocking-severities` | `critical` | Severities that fail the dependency audit of `checks`, `lowest` and `highest`, as in the action (`critical,high` blocks on high advisories too). `bc-report` keeps the action default: it is a report, not a gate, and `ci-required` does not need it. |
| `mutation` | `false` | Run the `mutation` job. |
| `mutation-min-covered-msi` | `80` | Minimum covered MSI of the mutants of the changed lines, as in the action. |
| `mutation-paths` | empty | Per-path thresholds, `<glob>=<msi>` items, gated on the MSI of all their mutants (uncovered ones included), as in the action. |
| `taint` | `false` | Run the `taint` job. |
| `coverage` | `false` | Run the `coverage` job. It is part of `ci-required`. |
| `coverage-floor` | `0` | Lowest line coverage the library accepts, in percent (0 to 100, decimals allowed); below it the `coverage` job fails. `0` only reports. |
| `coverage-php` | empty | The one PHP version that measures the coverage. Empty uses `static-checks-php`. |
| `timeout-minutes` | `30` | Timeout of each check job. |
| `dry-run` | `false` | Validate and plan every job only: no PHP set-up, no install, no check, no scan, no secret. |

Secret: `composer-auth` (optional), passed with one explicit line. Never `secrets: inherit`.

### Outputs

| Output | Meaning |
| --- | --- |
| `php-versions` | The PHP versions of the `checks` job, as a JSON array. |
| `bc-breaks` | Number of `@api` breaks that `bc-report` found. Empty without `bc-check` and in a dry run. |
| `bc-result` | `pass`, `break` or `error`. `error` means that `bc-report` did not finish, so it says nothing about breaks. Empty without `bc-check` and in a dry run. |
| `bc-baseline` | The baseline tag that `bc-report` compared with. Empty without `bc-check` and in a dry run. |
| `bc-mode` | `report` or `block`. Empty without `bc-check` and in a dry run. |
| `mutation-result` | `pass`, `fail`, `no-diff`, `no-mutants` or `error`; `no-diff` and `no-mutants` pass. Empty without `mutation` and in a dry run. |
| `mutation-covered-msi` | Covered MSI of the changed lines. Empty without a covered mutant, without `mutation` and in a dry run. |
| `mutation-survivors` | Number of surviving (escaped) mutants of the changed lines. Empty without `mutation` and in a dry run. |
| `mutation-uncovered` | Number of uncovered mutants of the changed lines: not part of the covered MSI, counted as not detected by a `mutation-paths` group. Empty without `mutation` and in a dry run. |
| `taint-result` | `pass`, `fail` or `error`. Empty without `taint` and in a dry run. |
| `taint-flows` | Number of taint flows. Empty without `taint` and in a dry run. |
| `coverage-result` | `pass`, `fail` or `error`. Empty without `coverage` and in a dry run. |
| `coverage-percent` | Line coverage of the library, in percent. Empty without `coverage` and in a dry run. |
| `release-tag-result` | `pass`, `fail` or `skip` (a dry run). Empty when the job did not run. |

### Permissions, concurrency and checkout

Every job asks for `contents: read` and nothing more. Every checkout uses `persist-credentials: false`; `bc-report`, `mutation`, `release-tag-pending` and (with `docs-only-paths` on a pull request) `changes` use `fetch-depth: 0`, because they read tags and the history of the base branch. The `composer-auth` secret reaches only the `with:` of the steps that install dependencies.

Each check job has its own `concurrency` group (workflow name, ref, PHP version), so a newer pull request run replaces an older one. That group is inside the called workflow and differs from the caller's, so it cannot cancel the caller's other jobs, and it cannot cancel a whole run when the caller has several jobs or workflows. A caller therefore also sets `concurrency` with `cancel-in-progress` on its own workflow.

**Do not put `paths-ignore` (or `paths`) on the `pull_request` trigger of a workflow whose `ci-required` is a required check.** A pull request that matches the filter starts no run, so the required check is never reported and the pull request waits forever. Filter inside the workflow instead: set `docs-only-paths`, and a documentation-only pull request still starts the workflow, skips the heavy jobs (`checks`, `lowest`, `highest`, `mutation`, `taint`), runs the cheap ones (`plan`, `changes`, `purity`, `release-tag-pending`) and reports `ci-required` as success.

### Example

```yaml
name: CI

on:
  # No paths-ignore here: ci-required is a required check and must report on every pull request.
  pull_request:
  push:
    branches:
      - main
  workflow_dispatch:

permissions: {}

# Cancels the older run of a pull request; a push to main is never cancelled.
concurrency:
  group: ci-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  ci:
    permissions:
      contents: read
    uses: <owner>/actions/.github/workflows/php-library-ci.yml@<sha40> # php-library-check-vX.Y.Z
    with:
      # A pull request that changes only these files skips the heavy jobs; ci-required still passes.
      docs-only-paths: |
        docs/**
        **/*.md
      # The Release PR runs the full matrix.
      full-matrix: ${{ startsWith(github.head_ref, 'release-please--') }}
      static-checks-php: "8.3"
      composer-scripts: check:schemas
      expect-majors: |
        symfony/console:8
      allowed-packages: |
        psr/*
        symfony/*
      bc-check: true
      # Opt-in: mutation testing of the changed lines and the taint analysis.
      mutation: true
      mutation-paths: |
        src/Security/*=95
      taint: true
    secrets:
      composer-auth: ${{ secrets.PHP_LIBRARY_CHECK_COMPOSER_AUTH }}
```

A schedule is a separate workflow of the caller (this repository never runs one) that calls the same workflow with `full-matrix: true`. Branch protection requires the check `ci / ci-required` and not `ci / bc-report`.

The `bc-report` output reaches the Release PR through the run summary: the Release PR runs the caller's CI, so the `bc-report` job of that run shows the markdown report in its summary, and `bc-breaks` and `bc-baseline` are outputs of the workflow for a later job of the caller (for example one that posts a comment, as in "Backward-compatibility check"). The report is never a required check by default.

### Family tooling standard

A library of the family keeps the tools that these checks call at the same bands, so that one workflow serves all of them and the same Composer scripts mean the same thing:

| Tool | Constraint | Composer script |
| --- | --- | --- |
| `rector/rector` | `^2.4` | `check:rector` (`rector process --dry-run --config=.php-rector.php`) |
| `friendsofphp/php-cs-fixer` | `^3.95` | `check:style` (`php-cs-fixer fix --dry-run --verbose --config=.php-cs-fixer.dist.php`) |
| `phpstan/phpstan` | `^2.1`, with `phpstan/phpstan-deprecation-rules` `^2.0` | `check:stan` (`phpstan analyse --configuration=.phpstan.neon`) |
| PHPStan ceiling | the file `.phpstan-ceiling.neon` | `check:stan:ceiling` (`phpstan analyse --configuration=.phpstan-ceiling.neon`) |

`.phpstan.neon` holds the level that the library passes today and `.phpstan-ceiling.neon` the highest level, as an advisory run that a library adds to `composer-scripts` only when it keeps that level green. The default script names of this action (`check:stan`, `check:style`, `check:rector`) are the family standard; a library that renames one passes the new name to the action, not to this workflow.
