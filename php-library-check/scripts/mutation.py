"""Mutation testing of a PHP library with Infection, scoped to a git diff.

Two subcommands, both called by action.yml:

  plan  validates the mutation, mutation-min-covered-msi, mutation-paths and
        mutation-git-diff-base inputs and prints what the check would do.
        Writes nothing and runs no tool, so a dry run can call it.
  run   without a diff base, reports "no diff" and passes. Otherwise
        downloads the Infection PHAR of INFECTION_VERSION, checks its SHA-256,
        runs it with --git-diff-lines --git-diff-base=<base>,
        --with-uncovered and --min-covered-msi=<threshold>, then gates each
        group of mutation-paths on its own threshold. Writes the survivors
        (text and JSON logs of Infection) to a report directory for upload,
        a short summary to the job summary and the step outputs. A diff
        that changes PHP files under the source directories but gets no
        mutant at all passes with the result no-mutants and a warning.

The library's own Infection configuration (infection.json5, infection.json
or their .dist variants) is used when it has one. Otherwise a temporary
configuration is written next to composer.json (Infection runs git from the
directory of its configuration, so it must be inside the checkout) with the
autoload directories of composer.json as sources, and removed afterwards.

mutation-paths: one "<glob>=<msi>" item per line (commas also separate
items). The glob is matched with fnmatch against the path of the mutated
file relative to the library directory; "*" also matches "/". The MSI of
all the mutants of the files that match, uncovered ones included, must
reach <msi>. A glob that
matches no *.php file under the Infection source directories (source.directories
of the library's Infection configuration, else the autoload directories of
composer.json; vendor and .git excluded) fails the run with the result
error, so tests/* or composer.json is refused. Example:

  src/Security/*=95
  src/Crypto/*.php=100

Covered MSI, as Infection computes it: detected mutants (killed, killed by
static analysis, timed out, errored, syntax errors) over covered mutants
(the detected ones plus the escaped ones), in percent. It gates the whole
diff against mutation-min-covered-msi; without a covered mutant that gate
passes. MSI, as Infection computes it: detected mutants over all mutants
(covered and uncovered), in percent. It gates each mutation-paths group, so
that an untested new file under a stricter path fails its group; a group
without any mutant passes. Uncovered mutants (on lines that no test runs)
are generated with --with-uncovered, so that a change that adds untested
code does not look like a change with nothing to mutate: they are counted in
the summary and the mutation-uncovered output.

PCOV: Infection 0.35.15 itself passes -d pcov.directory=<longest common
base path of the source directories> to the PHP of its initial test run
when pcov.directory is not set (PCOVDirectoryProvider), so code outside
src/ is covered too; the check therefore adds no PHP option for it, and
never sets pcov.directory (which would turn that off).

Standard library only. Run as ``python3 -I``.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Mapping, Sequence

# Infection runs as a PHAR from its GitHub release, pinned by version and
# SHA-256. Update both together (the PHAR is signed by the Infection key,
# infection.phar.asc on the same release).
INFECTION_VERSION = "0.35.15"
INFECTION_SHA256 = "3332e52a23bacbd8dccb1311d148d7ff588e41dd59ca1a53d0a251e22812ee18"
INFECTION_URL = f"https://github.com/infection/infection/releases/download/{INFECTION_VERSION}/infection.phar"
DEFAULT_MIN_COVERED_MSI = "80"
LIBRARY_CONFIGS = ("infection.json5", "infection.json", "infection.json5.dist", "infection.json.dist")
GENERATED_CONFIG = ".php-library-check-infection.json5"
# A git revision that cannot be read as an option or climb out of the ref
# namespace: a branch (origin/main), a tag or a commit SHA. "@" is allowed
# (a valid branch character, as in php-library-ci-check) but never "@{",
# which git reads as a reflog or upstream suffix (git check-ref-format).
DIFF_BASE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+@-]{0,255}")
MSI_RE = re.compile(r"(?:100(?:\.0{1,2})?|[1-9]?[0-9](?:\.[0-9]{1,2})?)")
# A mutation-paths glob: a relative path pattern, no option, no "..",
# no whitespace and no "=".
PATH_GLOB_RE = re.compile(r"[A-Za-z0-9_.*?\[\]/-]+")
# Keys of the Infection JSON log, by kind of mutant.
DETECTED_KINDS = ("killed", "killedByStaticAnalysis", "timeouted", "errored", "syntaxErrors")
ESCAPED_KIND = "escaped"
UNCOVERED_KIND = "uncovered"
SUMMARY_SURVIVORS = 20
DOWNLOAD_ATTEMPTS = 3


class MutationError(Exception):
    """A finding that stops the check; the message names the input or the cause."""


@dataclass(frozen=True)
class Options:
    enabled: bool
    min_covered_msi: float
    paths: tuple[tuple[str, float], ...]
    diff_base: str


def parse_bool(name: str, value: str) -> bool:
    if value not in ("true", "false"):
        raise MutationError(f"input {name} must be true or false, got {value!r}")
    return value == "true"


def parse_msi(name: str, value: str) -> float:
    """A percentage from 0 to 100 with at most two decimals."""
    if not MSI_RE.fullmatch(value):
        raise MutationError(f"input {name} must be a number from 0 to 100 (at most two decimals), got {value!r}")
    return float(value)


def parse_paths(value: str) -> tuple[tuple[str, float], ...]:
    """Parses mutation-paths: "<glob>=<msi>" items, one per line or separated by commas."""
    items: dict[str, float] = {}
    for raw in re.split(r"[,\n]", value):
        item = raw.strip()
        if not item:
            continue
        glob, sep, msi = item.partition("=")
        glob, msi = glob.strip(), msi.strip()
        if not sep or not glob or not msi:
            raise MutationError(f"input mutation-paths: {item!r} is not <glob>=<msi>")
        if (not PATH_GLOB_RE.fullmatch(glob) or glob.startswith(("/", "-"))
                or ".." in PurePosixPath(glob).parts):
            raise MutationError(f"input mutation-paths: {glob!r} is not a glob relative to path")
        if glob in items:
            raise MutationError(f"input mutation-paths names {glob!r} twice")
        items[glob] = parse_msi(f"mutation-paths ({glob})", msi)
    return tuple(items.items())


def parse_options(enabled: str, min_covered_msi: str, paths: str, diff_base: str) -> Options:
    """Validates the four inputs; the other three need mutation true when set."""
    on = parse_bool("mutation", enabled)
    threshold = parse_msi("mutation-min-covered-msi", min_covered_msi)
    groups = parse_paths(paths)
    if diff_base and (not DIFF_BASE_RE.fullmatch(diff_base) or ".." in diff_base or "@{" in diff_base
                      or diff_base.endswith((".lock", "/"))):
        raise MutationError(f"input mutation-git-diff-base must be a branch, tag or commit without '..', got {diff_base!r}")
    if not on and (groups or diff_base or threshold != float(DEFAULT_MIN_COVERED_MSI)):
        raise MutationError("inputs mutation-min-covered-msi, mutation-paths and mutation-git-diff-base need mutation true")
    return Options(on, threshold, groups, diff_base)


def format_msi(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def describe(options: Options) -> str:
    text = f"covered MSI of at least {format_msi(options.min_covered_msi)}"
    if options.paths:
        text += "; " + ", ".join(f"{glob} at least {format_msi(msi)}" for glob, msi in options.paths)
    return text


def command_plan(args: argparse.Namespace) -> int:
    options = parse_options(args.mutation, args.min_covered_msi, args.paths, args.git_diff_base)
    if not options.enabled:
        print("Mutation testing: off.")
        return 0
    verb = "Would" if args.dry_run == "true" else "Will"
    if not options.diff_base:
        print(f"{verb} report no diff and pass: mutation-git-diff-base is empty (not a pull request).")
        return 0
    print(
        f"{verb} run Infection {INFECTION_VERSION} (PHAR, SHA-256 checked) on the lines changed since "
        f"{options.diff_base}: {describe(options)}."
    )
    return 0


# --- run ---------------------------------------------------------------------


def download(url: str, target: Path, expected_sha256: str, opener: Callable = urllib.request.urlopen) -> Path:
    """Downloads url to target and checks its SHA-256; a mismatch deletes the file and fails."""
    last_error: Exception | None = None
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with opener(url, timeout=60) as response:
                data = response.read()
            break
        except OSError as error:
            last_error = error
            if attempt < DOWNLOAD_ATTEMPTS:
                time.sleep(2 * attempt)
    else:
        raise MutationError(f"downloading {url} failed: {last_error}")
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected_sha256:
        raise MutationError(f"{url} has SHA-256 {digest}, expected {expected_sha256}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def autoload_directories(library_dir: Path) -> list[str]:
    """The existing directories of the psr-4, psr-0 and classmap autoload of composer.json."""
    try:
        composer = json.loads((library_dir / "composer.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise MutationError(f"composer.json of the library is not readable JSON: {error}") from None
    autoload = composer.get("autoload") if isinstance(composer, dict) else None
    found: list[str] = []
    if isinstance(autoload, dict):
        values: list[object] = []
        for kind in ("psr-4", "psr-0"):
            mapping = autoload.get(kind)
            if isinstance(mapping, dict):
                values.extend(mapping.values())
        classmap = autoload.get("classmap")
        if isinstance(classmap, list):
            values.extend(classmap)
        for value in values:
            for item in value if isinstance(value, list) else [value]:
                if not isinstance(item, str):
                    continue
                name = item.strip().rstrip("/") or "."
                if (library_dir / name).is_dir() and name not in found:
                    found.append(name)
    if not found:
        raise MutationError("composer.json has no autoload directory: add an Infection configuration to the library")
    return found


def write_config(library_dir: Path, tmp_dir: Path) -> Path | None:
    """Writes the generated configuration, or returns None when the library has its own."""
    if any((library_dir / name).is_file() for name in LIBRARY_CONFIGS):
        return None
    config = library_dir / GENERATED_CONFIG
    config.write_text(
        json.dumps({"source": {"directories": autoload_directories(library_dir)}, "tmpDir": str(tmp_dir)}, indent=2),
        encoding="utf-8",
    )
    return config


def infection_command(phar: Path, options: Options, config: Path | None, json_log: Path, text_log: Path) -> list[str]:
    command = ["php", str(phar), "run", "--no-interaction", "--no-progress", "--threads=max"]
    if config is not None:
        command.append(f"--configuration={config.name}")
    command += [
        "--git-diff-lines", f"--git-diff-base={options.diff_base}", "--with-uncovered",
        f"--min-covered-msi={format_msi(options.min_covered_msi)}", "--ignore-msi-with-no-mutations",
        f"--logger-json={json_log}", f"--logger-text={text_log}", "--show-mutations=max",
    ]
    return command


@dataclass(frozen=True)
class Mutant:
    kind: str
    path: str
    line: int
    mutator: str


@dataclass(frozen=True)
class Score:
    detected: int
    escaped: int
    uncovered: int = 0

    @property
    def covered(self) -> int:
        return self.detected + self.escaped

    @property
    def total(self) -> int:
        return self.covered + self.uncovered

    @property
    def msi(self) -> float | None:
        """The covered MSI: detected over covered mutants; None without a covered mutant."""
        return None if self.covered == 0 else 100.0 * self.detected / self.covered

    @property
    def total_msi(self) -> float | None:
        """The MSI as Infection defines it: detected over all mutants, uncovered included; None without a mutant."""
        return None if self.total == 0 else 100.0 * self.detected / self.total


def relative_path(path: str, library_dir: Path) -> str:
    """The path of a mutated file relative to the library, or the path itself outside it."""
    candidate = Path(path)
    for root in (library_dir, library_dir.resolve()):
        for value in (candidate, candidate.resolve()):
            try:
                return value.relative_to(root).as_posix()
            except ValueError:
                continue
    return candidate.as_posix()


def read_mutants(log: Mapping[str, object], library_dir: Path) -> list[Mutant]:
    """The detected, escaped and uncovered mutants of an Infection JSON log."""
    mutants: list[Mutant] = []
    for kind in (*DETECTED_KINDS, ESCAPED_KIND, UNCOVERED_KIND):
        entries = log.get(kind) or []
        if not isinstance(entries, list):
            raise MutationError(f"the Infection JSON log has no list {kind!r}")
        for entry in entries:
            mutator = entry.get("mutator") if isinstance(entry, dict) else None
            if not isinstance(mutator, dict):
                raise MutationError(f"the Infection JSON log has a {kind} entry without mutator")
            mutants.append(Mutant(
                kind=kind,
                path=relative_path(str(mutator.get("originalFilePath", "")), library_dir),
                line=int(mutator.get("originalStartLine") or 0),
                mutator=str(mutator.get("mutatorName", "")),
            ))
    return mutants


def score(mutants: Sequence[Mutant]) -> Score:
    """The counts of a set of mutants: detected, escaped and uncovered."""
    escaped = sum(1 for mutant in mutants if mutant.kind == ESCAPED_KIND)
    detected = sum(1 for mutant in mutants if mutant.kind in DETECTED_KINDS)
    return Score(detected=detected, escaped=escaped, uncovered=uncovered(mutants))


def uncovered(mutants: Sequence[Mutant]) -> int:
    return sum(1 for mutant in mutants if mutant.kind == UNCOVERED_KIND)


def matches(glob: str, path: str) -> bool:
    return fnmatch.fnmatchcase(path, glob)


# Directories of the library root that hold no source of its own.
UNMATCHED_SKIP = (".git", "vendor")
JSON5_IDENTIFIER_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
JSON5_NUMBER_RE = re.compile(r"[0-9][0-9.eE+-]*")


def json5_to_json(text: str) -> str:
    """The JSON of a JSON5 document, for the subset an Infection configuration uses.

    Removes comments and trailing commas, quotes identifier keys and turns
    single-quoted strings into double-quoted ones. Anything else of JSON5 is
    left as is, so json.loads refuses it.
    """
    tokens: list[str] = []
    index, length = 0, len(text)
    while index < length:
        char = text[index]
        if char in "\"'":
            end, body = index + 1, []
            while end < length and text[end] != char:
                if text[end] == "\\" and end + 1 < length:
                    pair = text[end:end + 2]
                    body.append("'" if pair == "\\'" else pair)
                    end += 2
                    continue
                body.append('\\"' if text[end] == '"' else text[end])
                end += 1
            if end >= length:
                raise ValueError("unterminated string")
            tokens.append('"' + "".join(body) + '"')
            index = end + 1
        elif text.startswith("//", index):
            newline = text.find("\n", index)
            index = length if newline < 0 else newline
        elif text.startswith("/*", index):
            close = text.find("*/", index + 2)
            if close < 0:
                raise ValueError("unterminated comment")
            index = close + 2
        elif (number := JSON5_NUMBER_RE.match(text, index)) is not None:
            tokens.append(number.group(0))
            index = number.end()
        elif (word := JSON5_IDENTIFIER_RE.match(text, index)) is not None:
            value = word.group(0)
            tokens.append(value if value in ("true", "false", "null") else json.dumps(value))
            index = word.end()
        else:
            tokens.append(char)
            index += 1
    kept: list[str] = []
    for position, token in enumerate(tokens):
        if token == ",":
            following = next((item for item in tokens[position + 1:] if not item.isspace()), "")
            if following in ("}", "]"):
                continue
        kept.append(token)
    return "".join(kept)


def source_directories(library_dir: Path) -> list[str]:
    """The directories Infection mutates, relative to the library directory.

    source.directories of the library's Infection configuration (the first of
    LIBRARY_CONFIGS that exists, as Infection picks it), or the autoload
    directories of composer.json, as in the generated configuration.
    """
    for name in LIBRARY_CONFIGS:
        path = library_dir / name
        if not path.is_file():
            continue
        try:
            config = json.loads(json5_to_json(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            raise MutationError(f"{name} of the library is not readable JSON5: {error}") from None
        source = config.get("source") if isinstance(config, dict) else None
        directories = source.get("directories") if isinstance(source, dict) else None
        if not isinstance(directories, list) or not directories or not all(isinstance(item, str) for item in directories):
            raise MutationError(f"{name} of the library has no source.directories list")
        found: list[str] = []
        for item in directories:
            directory = os.path.normpath(item.strip()) if item.strip() else "."
            if directory not in found:
                found.append(directory)
        return found
    return autoload_directories(library_dir)


def unmatched_globs(options: Options, library_dir: Path) -> list[str]:
    """The mutation-paths globs that match no PHP file that Infection can mutate.

    The candidates are the *.php files under the source directories of
    Infection (source_directories; vendor and .git of the library root
    excluded). Same matching as the gate: fnmatchcase on the path relative
    to the library directory. A glob that matches no candidate (a typo, a
    moved directory, tests/* or composer.json) would never apply its
    threshold, so it is an error.
    """
    pending = [glob for glob, _ in options.paths]
    if not pending:
        return []
    for directory in source_directories(library_dir):
        for root, dirs, files in os.walk(library_dir / directory):
            relative = Path(os.path.relpath(root, library_dir))
            if relative == Path("."):
                dirs[:] = [name for name in dirs if name not in UNMATCHED_SKIP]
            for name in files:
                if not name.endswith(".php"):
                    continue
                path = (relative / name).as_posix()
                pending = [glob for glob in pending if not matches(glob, path)]
                if not pending:
                    return []
    return pending


# The metric of a gate: the covered MSI (uncovered mutants left out) for
# the global gate, the MSI of all mutants (uncovered ones count as not
# detected) for a mutation-paths group.
COVERED_MSI = "covered MSI"
TOTAL_MSI = "MSI"


@dataclass(frozen=True)
class Gate:
    name: str
    threshold: float
    score: Score
    metric: str = COVERED_MSI

    @property
    def msi(self) -> float | None:
        return self.score.total_msi if self.metric == TOTAL_MSI else self.score.msi

    @property
    def passed(self) -> bool:
        msi = self.msi
        return msi is None or msi + 1e-9 >= self.threshold


def gates(options: Options, mutants: Sequence[Mutant]) -> list[Gate]:
    """The global gate, then one gate per mutation-paths group.

    The global gate is on the covered MSI, as Infection's --min-covered-msi.
    A group is on the MSI of all its mutants (Infection's MSI: detected over
    every mutant, uncovered ones included), so that new code without a test
    under a stricter path fails its group instead of passing with no covered
    mutant.
    """
    result = [Gate("all changed lines", options.min_covered_msi, score(mutants), COVERED_MSI)]
    for glob, threshold in options.paths:
        group = [mutant for mutant in mutants if matches(glob, mutant.path)]
        result.append(Gate(glob, threshold, score(group), TOTAL_MSI))
    return result


def render_summary(base: str, results: Sequence[Gate], mutants: Sequence[Mutant], artifact: str) -> str:
    lines = ["## Mutation testing (Infection)", "", f"Lines changed since `{base}`. Infection {INFECTION_VERSION}.", ""]
    total = results[0].score
    not_covered = uncovered(mutants)
    note = (f"{not_covered} uncovered mutant(s): changed lines that no test runs. They are not part of the covered MSI "
            "of the global gate; a mutation-paths group counts them as not detected." if not_covered else "")
    if total.covered == 0 and len(results) == 1:
        lines.append("No covered mutant on the changed lines: nothing to gate.")
        if note:
            lines += ["", note]
        return "\n".join(lines) + "\n"
    lines += ["| Scope | Metric | Mutants | Escaped | Uncovered | Score | Required | Result |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for gate in results:
        msi = "n/a" if gate.msi is None else format_msi(gate.msi)
        counted = gate.score.total if gate.metric == TOTAL_MSI else gate.score.covered
        verdict = "pass" if gate.passed else "fail"
        lines.append(
            f"| `{gate.name}` | {gate.metric} | {counted} | {gate.score.escaped} | {gate.score.uncovered} | {msi} "
            f"| {format_msi(gate.threshold)} | {verdict} |"
        )
    survivors = [mutant for mutant in mutants if mutant.kind == ESCAPED_KIND]
    if survivors:
        lines += ["", f"Surviving mutants ({len(survivors)}; the full list is in the artifact `{artifact}`):", ""]
        for mutant in survivors[:SUMMARY_SURVIVORS]:
            lines.append(f"- `{mutant.path}:{mutant.line}` {mutant.mutator}")
        if len(survivors) > SUMMARY_SURVIVORS:
            lines.append(f"- and {len(survivors) - SUMMARY_SURVIVORS} more")
    if note:
        lines += ["", note]
    return "\n".join(lines) + "\n"


def write_outputs(path: str, values: Mapping[str, str]) -> None:
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def append_summary(path: str, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def escape_data(value: str) -> str:
    """The message of a workflow command: "%" and line breaks escaped, so that it stays one command."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def print_untrusted(text: str) -> None:
    """Prints text derived from the output of a tool with the workflow commands stopped.

    No line of it can then run as a workflow command (an annotation, a mask,
    a group). The token is random for each call, so the text cannot end the
    pause itself.
    """
    token = secrets.token_hex(16)
    print(f"::stop-commands::{token}", flush=True)
    print(text, flush=True)
    print(f"::{token}::", flush=True)


def run_infection(command: Sequence[str], cwd: Path) -> int:
    print(f"::group::{' '.join(command)}", flush=True)
    result = subprocess.run(list(command), cwd=cwd, check=False)
    print("::endgroup::", flush=True)
    return result.returncode


@dataclass(frozen=True)
class Outcome:
    result: str
    msi: str
    survivors: int
    uncovered: int
    summary: str
    warning: str = ""


def git_output(command: Sequence[str], cwd: Path) -> str:
    result = subprocess.run(list(command), cwd=cwd, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise MutationError(f"{' '.join(command[:3])} failed with exit code {result.returncode}")
    return result.stdout


def changed_source_files(library_dir: Path, base: str, run: Callable = git_output) -> list[str]:
    """The *.php files under the Infection source directories that the diff adds or modifies.

    The same diff as Infection's --git-diff-lines: from the merge base of
    base and HEAD to the working tree, added and modified files only.
    Paths are relative to the library directory; vendor and .git of the
    library root never count.
    """
    reference = run(["git", "merge-base", base, "HEAD"], library_dir).strip()
    directories = source_directories(library_dir)
    names = run(["git", "-c", "core.quotepath=off", "--no-pager", "diff", reference, "--no-ext-diff", "--name-only",
                 "--relative", "--diff-filter=AM", "--", *directories], library_dir)
    files: list[str] = []
    for name in names.splitlines():
        if not name.endswith(".php") or PurePosixPath(name).parts[0] in UNMATCHED_SKIP:
            continue
        files.append(name)
    return files


def no_mutant(options: Options, library_dir: Path, artifact: str, changed: Callable) -> Outcome:
    """The outcome of a run that generated no mutant at all.

    When the diff touches no PHP file under the source directories, there
    was nothing to mutate and the check passes. When it does, Infection
    found nothing to mutate in those changes (comments, declarations only),
    or the library's Infection configuration (source.excludes,
    ignoreSourceCodeByRegex, the mutators and their ignore lists) removed
    every mutant: the check passes with the result no-mutants and a warning.
    """
    summary = render_summary(options.diff_base, gates(options, []), [], artifact)
    files = changed(library_dir, options.diff_base)
    if not files:
        return Outcome("pass", "", 0, 0, summary)
    shown = ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
    warning = (f"Infection generated no mutant although the diff changes {len(files)} PHP file(s) under the source "
               f"directories ({shown}). Check that the Infection configuration of the library (source.excludes, "
               "ignoreSourceCodeByRegex, mutators and their ignore lists) does not remove them.")
    return Outcome("no-mutants", "", 0, 0, summary + "\n" + warning + "\n", warning)


def evaluate(options: Options, library_dir: Path, report_dir: Path, status: int, artifact: str,
             changed: Callable = changed_source_files) -> Outcome:
    """Reads the JSON log after Infection and gates it."""
    json_log = report_dir / "infection.json"
    if not json_log.is_file():
        if status != 0:
            raise MutationError(f"Infection failed with exit code {status} and wrote no report")
        return no_mutant(options, library_dir, artifact, changed)
    try:
        log = json.loads(json_log.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise MutationError(f"the Infection JSON log is not readable: {error}") from None
    if not isinstance(log, dict):
        raise MutationError("the Infection JSON log is not an object")
    mutants = read_mutants(log, library_dir)
    if not mutants:
        if status != 0:
            raise MutationError(f"Infection failed with exit code {status} and generated no mutant")
        return no_mutant(options, library_dir, artifact, changed)
    results = gates(options, mutants)
    not_covered = uncovered(mutants)
    # Infection counts a covered MSI of 0 when every mutant is uncovered, and
    # its --min-covered-msi then fails; this gate passes a scope without a
    # covered mutant, so that exit status is expected.
    only_uncovered = results[0].score.covered == 0 and not_covered > 0 and options.min_covered_msi > 0
    if status != 0 and results[0].passed and not only_uncovered:
        raise MutationError(f"Infection failed with exit code {status} although the covered MSI reached the threshold")
    msi = results[0].score.msi
    return Outcome(
        result="pass" if all(gate.passed for gate in results) else "fail",
        msi="" if msi is None else format_msi(msi),
        survivors=results[0].score.escaped,
        uncovered=not_covered,
        summary=render_summary(options.diff_base, results, mutants, artifact),
    )


def command_run(args: argparse.Namespace, opener: Callable = urllib.request.urlopen, runner: Callable = run_infection,
                changed: Callable = changed_source_files) -> int:
    options = parse_options(args.mutation, args.min_covered_msi, args.paths, args.git_diff_base)
    if not options.enabled:
        return 0
    if not options.diff_base:
        message = "No diff: mutation-git-diff-base is empty (not a pull request). Mutation testing passes without running."
        print(message, flush=True)
        append_summary(args.summary_file, f"## Mutation testing (Infection)\n\n{message}\n")
        write_outputs(args.github_output, {
            "mutation-result": "no-diff", "mutation-covered-msi": "", "mutation-survivors": "0", "mutation-uncovered": "0",
        })
        return 0
    library_dir = Path(args.library_dir)
    work = Path(args.work_dir).resolve()
    report_dir = work / "report"
    report_dir.mkdir(parents=True, exist_ok=True)
    config: Path | None = None
    try:
        missing = unmatched_globs(options, library_dir)
        if missing:
            raise MutationError(
                "input mutation-paths: no PHP file under the Infection source directories "
                f"({', '.join(source_directories(library_dir))}, relative to path) matches "
                + ", ".join(repr(glob) for glob in missing)
            )
        phar = download(INFECTION_URL, work / "infection.phar", INFECTION_SHA256, opener)
        config = write_config(library_dir, work / "tmp")
        command = infection_command(phar, options, config, report_dir / "infection.json", report_dir / "survivors.txt")
        status = runner(command, library_dir)
        outcome = evaluate(options, library_dir, report_dir, status, args.artifact_name, changed)
    except MutationError as error:
        message = f"Mutation testing could not run: {error}"
        append_summary(args.summary_file, f"## Mutation testing (Infection)\n\n{message}\n")
        write_outputs(args.github_output, {"mutation-result": "error", "mutation-report": str(report_dir)})
        print(f"::error::{escape_data(message)}", flush=True)
        return 1
    finally:
        if config is not None:
            config.unlink(missing_ok=True)
    append_summary(args.summary_file, outcome.summary)
    write_outputs(args.github_output, {
        "mutation-result": outcome.result, "mutation-covered-msi": outcome.msi,
        "mutation-survivors": str(outcome.survivors), "mutation-uncovered": str(outcome.uncovered),
        "mutation-report": str(report_dir),
    })
    print_untrusted(outcome.summary)
    if outcome.warning:
        print(f"::warning::{escape_data(outcome.warning)}", flush=True)
    if outcome.result == "fail":
        print(f"::error::Mutation testing failed: {describe(options)} not reached", flush=True)
        return 1
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    run = sub.add_parser("run")
    for command in (plan, run):
        command.add_argument("--mutation", default="false")
        command.add_argument("--min-covered-msi", default=DEFAULT_MIN_COVERED_MSI)
        command.add_argument("--paths", default="")
        command.add_argument("--git-diff-base", default="")
    plan.add_argument("--dry-run", default="false")
    run.add_argument("--library-dir", required=True)
    run.add_argument("--work-dir", required=True)
    run.add_argument("--artifact-name", default="")
    run.add_argument("--summary-file", default="")
    run.add_argument("--github-output", default="")
    return root


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return {"plan": command_plan, "run": command_run}[args.command](args)
    except MutationError as error:
        print(f"::error::{escape_data(str(error))}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
