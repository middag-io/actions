"""Fails when an open-source PHP package depends on, calls or imports a denied package.

Two subcommands, both called by action.yml:

  plan  validates the inputs and prints what the check would scan. Writes
        nothing else; a dry run stops here.
  run   scans the project and prints every hit as ``file:line: reason``.

What is scanned, and only that (prose such as a README is never read):

  * composer.json: ``require`` and ``require-dev`` against forbidden-packages,
    the values of ``scripts`` against forbidden-binaries;
  * composer.lock: ``packages`` and ``packages-dev`` against
    forbidden-packages, so a transitive dependency fails;
  * every file under ``bin/`` against forbidden-binaries, and in every
    ``.github/workflows/*.yml`` only the ``run:`` values (one line or a block
    scalar with its continuation), so a ``with:`` input, a step name or a
    comment that merely names the binary is not an invocation;
  * every ``*.php`` file under the source directories against
    forbidden-namespaces.

Standard library only. Run as ``python3 -I``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

SEGMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class CheckError(Exception):
    """A finding that stops the check; the message names the input or file."""


@dataclass(frozen=True)
class Hit:
    file: str
    line: int
    reason: str

    def render(self) -> str:
        return f"{self.file}:{self.line}: {self.reason}"


@dataclass(frozen=True)
class Denylist:
    packages: tuple[re.Pattern[str], ...]
    binaries: tuple[re.Pattern[str], ...]
    namespaces: tuple[re.Pattern[str], ...]
    package_names: tuple[str, ...]
    binary_names: tuple[str, ...]
    namespace_names: tuple[str, ...]


def split_list(value: str) -> tuple[str, ...]:
    """Reads a list separated by commas, spaces or new lines."""
    return tuple(item for item in re.split(r"[,\s]+", value) if item)


def parse_bool(name: str, value: str) -> bool:
    if value in ("true", "false"):
        return value == "true"
    raise CheckError(f"input {name} must be true or false, got {value!r}")


def compile_packages(items: Sequence[str]) -> tuple[re.Pattern[str], ...]:
    """Each item is a package name or a regular expression that must match a whole name."""
    patterns = []
    for item in items:
        try:
            patterns.append(re.compile(item, re.IGNORECASE))
        except re.error as error:
            raise CheckError(f"input forbidden-packages: {item!r} is not a valid regular expression: {error}") from error
    return tuple(patterns)


def compile_binaries(items: Sequence[str]) -> tuple[re.Pattern[str], ...]:
    """A binary matches as a whole word: not inside a longer name or path segment."""
    for item in items:
        if "/" in item:
            raise CheckError(f"input forbidden-binaries: {item!r} must be a binary name, not a path")
    return tuple(re.compile(r"(?<![\w-])" + re.escape(item) + r"(?![\w-])") for item in items)


def compile_namespaces(items: Sequence[str]) -> tuple[re.Pattern[str], ...]:
    """A namespace prefix matches as written (or doubled in a string) and never inside a longer name."""
    patterns = []
    for item in items:
        segments = item.strip("\\").split("\\")
        if not all(SEGMENT.fullmatch(segment) for segment in segments):
            raise CheckError(f"input forbidden-namespaces: {item!r} is not a PHP namespace prefix such as Vendor\\Package")
        body = r"\\{1,2}".join(re.escape(segment) for segment in segments)
        patterns.append(re.compile(r"(?<![A-Za-z0-9_])" + body + r"(?![A-Za-z0-9_])"))
    return tuple(patterns)


def build_denylist(packages: str, binaries: str, namespaces: str) -> Denylist:
    package_names, binary_names, namespace_names = split_list(packages), split_list(binaries), split_list(namespaces)
    if not (package_names or binary_names or namespace_names):
        raise CheckError("forbidden-packages, forbidden-binaries and forbidden-namespaces are all empty; set at least one (the php-library-ci workflow skips this check only with purity: false)")
    return Denylist(
        compile_packages(package_names), compile_binaries(binary_names), compile_namespaces(namespace_names),
        package_names, binary_names, namespace_names,
    )


def resolve_directory(workspace: Path, value: str) -> Path:
    """Resolves path inside the workspace; refuses one that leaves it."""
    if not value or Path(value).is_absolute():
        raise CheckError(f"input path must be a relative directory, got {value!r}")
    root = workspace.resolve()
    directory = (root / value).resolve()
    if directory != root and root not in directory.parents:
        raise CheckError(f"input path {value!r} leaves the checkout")
    if not (directory / "composer.json").is_file():
        raise CheckError(f"input path {value!r} has no composer.json")
    return directory


def resolve_sources(directory: Path, value: str) -> tuple[str, ...]:
    sources = split_list(value)
    for source in sources:
        if Path(source).is_absolute() or ".." in Path(source).parts:
            raise CheckError(f"input source-directories: {source!r} must be a relative directory inside the path")
    return tuple(source.strip("/") for source in sources)


def read_json(path: Path) -> Mapping[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CheckError(f"cannot read {path.name}: {error}") from error
    if not isinstance(data, dict):
        raise CheckError(f"{path.name} is not a JSON object")
    return data


def locate(lines: Sequence[str], pattern: str, section: str | None = None) -> int:
    """Returns the 1-based line of the first match of pattern, after the line that opens section."""
    start = 0
    if section is not None:
        opener = re.compile(r'^\s*"' + re.escape(section) + r'"\s*:')
        start = next((index for index, line in enumerate(lines) if opener.search(line)), 0)
    matcher = re.compile(pattern)
    for index in range(start, len(lines)):
        if matcher.search(lines[index]):
            return index + 1
    return 1


def matching(patterns: Sequence[re.Pattern[str]], name: str) -> bool:
    return any(pattern.fullmatch(name) for pattern in patterns)


def script_values(value: object) -> list[str]:
    """Flattens the command or the list of commands of one Composer script."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for entry in value for item in script_values(entry)]
    return []


def scan_composer_json(directory: Path, denylist: Denylist) -> list[Hit]:
    data = read_json(directory / "composer.json")
    lines = (directory / "composer.json").read_text(encoding="utf-8").splitlines()
    hits = []
    for section in ("require", "require-dev"):
        entries = data.get(section) or {}
        if not isinstance(entries, dict):
            raise CheckError(f"composer.json: {section} is not an object")
        for name in entries:
            if matching(denylist.packages, name):
                line = locate(lines, r'"' + re.escape(name) + r'"\s*:', section)
                hits.append(Hit("composer.json", line, f"{section} declares the forbidden package {name}"))
    scripts = data.get("scripts") or {}
    if not isinstance(scripts, dict):
        raise CheckError("composer.json: scripts is not an object")
    for script, value in scripts.items():
        for command in script_values(value):
            for name, pattern in zip(denylist.binary_names, denylist.binaries):
                if pattern.search(command):
                    line = locate(lines, pattern.pattern, "scripts")
                    hits.append(Hit("composer.json", line, f"script {script} calls the forbidden binary {name}"))
    return hits


def scan_composer_lock(directory: Path, denylist: Denylist) -> list[Hit]:
    path = directory / "composer.lock"
    if not path.is_file():
        return []
    data = read_json(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    hits = []
    for section in ("packages", "packages-dev"):
        entries = data.get(section) or []
        if not isinstance(entries, list):
            raise CheckError(f"composer.lock: {section} is not a list")
        for entry in entries:
            name = entry.get("name") if isinstance(entry, dict) else None
            if isinstance(name, str) and matching(denylist.packages, name):
                line = locate(lines, r'"name"\s*:\s*"' + re.escape(name) + '"', section)
                hits.append(Hit("composer.lock", line, f"{section} locks the forbidden package {name}"))
    return hits


def text_files(directory: Path, patterns: Sequence[str]) -> list[Path]:
    found: set[Path] = set()
    for pattern in patterns:
        found.update(path for path in directory.glob(pattern) if path.is_file() and not path.is_symlink())
    return sorted(found)


RUN_KEY = re.compile(r"^(\s*(?:-\s+)*)run\s*:(?:\s+(.*))?$")


def workflow_run_lines(lines: Sequence[str]) -> list[tuple[int, str]]:
    """Returns (1-based line, text) of every ``run:`` value of a workflow.

    A minimal indentation-based reader, not a YAML parser: a ``run:`` key opens
    a value made of the rest of its line and of every following line that is
    blank or indented deeper than the key (a ``|`` or ``>`` block scalar, or a
    plain multi-line scalar). Shell comment lines inside the value and a plain
    trailing `` # comment`` are dropped. Other keys (``with:``, ``name:``) and
    YAML comments are never returned.
    """
    found: list[tuple[int, str]] = []
    key_indent = None
    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if key_indent is not None:
            if not stripped or indent > key_indent:
                if stripped and not stripped.startswith("#"):
                    found.append((number, line))
                continue
            key_indent = None
        match = RUN_KEY.match(line)
        if not match:
            continue
        key_indent = len(match.group(1))  # column of the key, after any "- " marker
        value = match.group(2) or ""
        if re.match(r"^[|>][+-]?\d*\s*(#.*)?$", value):
            continue
        value = re.sub(r"\s#.*$", "", value)
        if value.strip():
            found.append((number, value))
    return found


def scan_lines(directory: Path, files: Sequence[Path], patterns: Sequence[re.Pattern[str]], reason: str) -> list[Hit]:
    hits = []
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue  # a binary file holds no readable call
        relative = path.relative_to(directory).as_posix()
        numbered = list(enumerate(lines, start=1))
        if relative.startswith(".github/workflows/"):
            numbered = workflow_run_lines(lines)
        for number, text in numbered:
            for pattern in patterns:
                match = pattern.search(text)
                if match:
                    hits.append(Hit(relative, number, reason.format(match.group(0).replace("\\\\", "\\"))))
    return hits


def scan(directory: Path, denylist: Denylist, sources: Sequence[str]) -> tuple[list[Hit], int]:
    """Returns the hits and the number of files read."""
    hits = scan_composer_json(directory, denylist) + scan_composer_lock(directory, denylist)
    scanned = 1 + (directory / "composer.lock").is_file()
    if denylist.binaries:
        files = text_files(directory, ["bin/**/*", ".github/workflows/*.yml", ".github/workflows/*.yaml"])
        scanned += len(files)
        hits += scan_lines(directory, files, denylist.binaries, "calls the forbidden binary {}")
    if denylist.namespaces:
        files = text_files(directory, [f"{source}/**/*.php" for source in sources])
        scanned += len(files)
        hits += scan_lines(directory, files, denylist.namespaces, "uses the forbidden namespace {}")
    return hits, scanned


def write_outputs(github_output: str, outputs: Mapping[str, str]) -> None:
    if not github_output:
        return
    with open(github_output, "a", encoding="utf-8") as handle:
        for key, value in outputs.items():
            handle.write(f"{key}={value}\n")


def write_summary(summary_file: str, hits: Sequence[Hit], scanned: int) -> None:
    if not summary_file:
        return
    lines = ["### OSS purity check", ""]
    if hits:
        lines += [f"{len(hits)} violations in {scanned} files:", "", "```text", *(hit.render() for hit in hits), "```"]
    else:
        lines.append(f"No violation in {scanned} files.")
    with open(summary_file, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def prepare(args: argparse.Namespace) -> tuple[Path, Denylist, tuple[str, ...]]:
    denylist = build_denylist(args.forbidden_packages, args.forbidden_binaries, args.forbidden_namespaces)
    directory = resolve_directory(Path(args.workspace), args.path)
    return directory, denylist, resolve_sources(directory, args.source_directories)


def run_plan(args: argparse.Namespace) -> int:
    dry_run = parse_bool("dry-run", args.dry_run)
    directory, denylist, sources = prepare(args)
    print(("would scan: " if dry_run else "plan: ") + str(directory))
    print("forbidden packages: " + (", ".join(denylist.package_names) or "none"))
    print("forbidden binaries: " + (", ".join(denylist.binary_names) or "none"))
    print("forbidden namespaces: " + (", ".join(denylist.namespace_names) or "none") + " in " + (", ".join(sources) or "no directory"))
    return 0


def run_check(args: argparse.Namespace) -> int:
    directory, denylist, sources = prepare(args)
    hits, scanned = scan(directory, denylist, sources)
    for hit in hits:
        print(hit.render())
    write_summary(args.summary_file, hits, scanned)
    write_outputs(args.github_output, {"violations": str(len(hits)), "scanned-files": str(scanned)})
    print(f"{len(hits)} violations in {scanned} files")
    if hits:
        raise CheckError(f"{len(hits)} violations of the open-source boundary; see the list above")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return run_plan(args) if args.command == "plan" else run_check(args)
    except CheckError as error:
        print(f"::error::{error}", flush=True)
        return 1


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    for name in ("plan", "run"):
        sub = commands.add_parser(name)
        sub.add_argument("--workspace", default=".")
        sub.add_argument("--path", default=".")
        sub.add_argument("--forbidden-packages", default="")
        sub.add_argument("--forbidden-binaries", default="")
        sub.add_argument("--forbidden-namespaces", default="")
        sub.add_argument("--source-directories", default="src, classes")
        sub.add_argument("--github-output", default="")
        if name == "plan":
            sub.add_argument("--dry-run", default="false")
        else:
            sub.add_argument("--summary-file", default="")
    return root


if __name__ == "__main__":
    sys.exit(main())
