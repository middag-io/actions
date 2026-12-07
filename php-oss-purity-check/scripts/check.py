"""Fails when an open-source PHP package leaves its allowlist.

Two subcommands, both called by action.yml:

  plan  validates the inputs and prints what the check would scan. Writes
        nothing else; a dry run stops here.
  run   scans the project and prints every hit as ``file:line: reason``.

The main input is ``allowed-packages``: globs of the vendors and packages that
may be a runtime dependency (``vendor/*``, ``vendor/package``). The optional
``allowed-namespaces`` lists namespaces of a host API that is not a Composer
package (a framework or CMS the library adapts); it never widens the
composer.json and composer.lock checks. The optional ``allowed-imports``
narrows the PHP sources check: globs of the packages whose namespaces the
sources may import, which should match the direct ``require`` of
composer.json. Set, a source name of a package fails unless that package is
in ``allowed-imports``, in ``allowed-packages`` and in the direct ``require``,
so a transitive package that only the lock holds can be allowed at runtime
without being importable. Empty, every allowed package is importable. What is
scanned, and only that (prose such as a README is never read):

  * composer.json: every ``require`` entry must match the allowlist; ``php``,
    ``ext-*``, ``lib-*`` and ``composer-*`` platform entries are ignored, and
    ``require-dev`` is not checked;
  * composer.lock: every runtime ``packages`` entry must match the allowlist,
    so a transitive dependency outside it fails (``packages-dev`` is not);
  * every ``*.php`` file under the source directories, read as code only (inline
    HTML, strings, heredoc and nowdoc and comments are skipped; attributes are
    code): a ``use`` import or a fully qualified name (with a leading backslash) must be in the library's
    own namespaces (its composer.json ``autoload`` and ``autoload-dev``
    psr-4/psr-0), in a namespace PHP itself provides, or in a namespace of an
    allowed package, read from the ``autoload`` section of that package in
    composer.lock. Names without a namespace separator are global and are
    never checked. Without a composer.lock, an allowed package is recognised
    by its vendor: the first namespace segment equals the vendor of an allowlist
    glob that has a literal vendor. With ``allowed-imports`` set, only the
    packages it matches, in the direct ``require``, give namespaces (without a
    lock: only the literal vendors of its globs that the direct ``require``
    names).

Binaries called by scripts, ``bin/`` or workflows are not checked: telling a
tool of the allowed packages from a shell builtin or a system command needs a
shell parser, and a heuristic fails on every project.

Standard library only. Run as ``python3 -I``.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

# Namespaces that PHP itself ships (extensions with a namespace, 8.2 and later).
CORE_NAMESPACES = ("Random", "Dom", "Pdo", "Uri")
PLATFORM = re.compile(r"^(php(-[a-z0-9]+)?|ext-.+|lib-.+|composer(-[a-z-]+)?)$", re.IGNORECASE)
NAME = r"[A-Za-z_][A-Za-z0-9_]*"


class CheckError(Exception):
    """A finding that stops the check; the message names the input or file."""


@dataclass(frozen=True)
class Hit:
    file: str
    line: int
    reason: str

    def render(self) -> str:
        return f"{self.file}:{self.line}: {self.reason}"


def split_list(value: str) -> tuple[str, ...]:
    """Reads a list separated by commas, spaces or new lines."""
    return tuple(item for item in re.split(r"[,\s]+", value) if item)


def parse_bool(name: str, value: str) -> bool:
    if value in ("true", "false"):
        return value == "true"
    raise CheckError(f"input {name} must be true or false, got {value!r}")


def build_allowlist(value: str) -> tuple[str, ...]:
    items = tuple(item.lower() for item in split_list(value))
    if not items:
        raise CheckError("allowed-packages is empty; list the vendors or packages the library may depend on, such as vendor/* (the php-library-ci workflow skips this check only with purity: false)")
    for item in items:
        if not re.fullmatch(r"[a-z0-9_.*-]+/[a-z0-9_.*-]+", item):
            raise CheckError(f"input allowed-packages: {item!r} is not a package name or a glob such as vendor/* or vendor/package")
    return items


def build_imports(value: str) -> tuple[str, ...]:
    """Globs of the packages the sources may import; empty keeps every allowed package importable."""
    items = tuple(item.lower() for item in split_list(value))
    for item in items:
        if not re.fullmatch(r"[a-z0-9_.*-]+/[a-z0-9_.*-]+", item):
            raise CheckError(f"input allowed-imports: {item!r} is not a package name or a glob such as vendor/* or vendor/package")
    return items


def build_namespaces(value: str) -> tuple[str, ...]:
    """Namespace prefixes of host APIs: names such as ``Host\\Api`` or globs such as ``host_*``."""
    items = split_list(value)
    for item in items:
        if not re.fullmatch(r"\\?[A-Za-z_*][A-Za-z0-9_*]*(?:\\[A-Za-z_*][A-Za-z0-9_*]*)*\\?", item):
            raise CheckError(f"input allowed-namespaces: {item!r} is not a namespace such as Host\\Api or a glob such as host_*")
        # A first segment that opens with a wildcard ('*', '*\\Api') would allow
        # every global namespace, which turns the import check off.
        if item.strip("\\").startswith("*"):
            raise CheckError(f"input allowed-namespaces: {item!r} starts with a wildcard; name the host namespace first, such as host_*")
    return tuple(item.strip("\\").lower() for item in items)


def allowed(allowlist: Sequence[str], name: str) -> bool:
    return any(fnmatch.fnmatchcase(name.lower(), pattern) for pattern in allowlist)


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


def scan_composer_json(directory: Path, allowlist: Sequence[str]) -> list[Hit]:
    data = read_json(directory / "composer.json")
    lines = (directory / "composer.json").read_text(encoding="utf-8").splitlines()
    entries = data.get("require") or {}
    if not isinstance(entries, dict):
        raise CheckError("composer.json: require is not an object")
    hits = []
    for name in entries:
        if not PLATFORM.match(name) and not allowed(allowlist, name):
            line = locate(lines, r'"' + re.escape(name) + r'"\s*:', "require")
            hits.append(Hit("composer.json", line, f"require declares {name}, which is not in the allowlist"))
    return hits


def lock_packages(directory: Path) -> list[Mapping[str, object]] | None:
    path = directory / "composer.lock"
    if not path.is_file():
        return None
    entries = read_json(path).get("packages") or []
    if not isinstance(entries, list):
        raise CheckError("composer.lock: packages is not a list")
    return [entry for entry in entries if isinstance(entry, dict) and isinstance(entry.get("name"), str)]


def scan_composer_lock(directory: Path, allowlist: Sequence[str]) -> list[Hit]:
    entries = lock_packages(directory)
    if not entries:
        return []
    lines = (directory / "composer.lock").read_text(encoding="utf-8").splitlines()
    hits = []
    for entry in entries:
        name = str(entry["name"])
        if not allowed(allowlist, name):
            line = locate(lines, r'"name"\s*:\s*"' + re.escape(name) + '"', "packages")
            hits.append(Hit("composer.lock", line, f"packages locks {name}, which is not in the allowlist"))
    return hits


def autoload_namespaces(section: object) -> list[str]:
    """Namespace prefixes of an autoload (or autoload-dev) section: psr-4 and psr-0 keys."""
    found: list[str] = []
    if isinstance(section, dict):
        for kind in ("psr-4", "psr-0"):
            mapping = section.get(kind)
            if isinstance(mapping, dict):
                found += [key.strip("\\") for key in mapping if isinstance(key, str) and key.strip("\\")]
    return found


def direct_requires(directory: Path) -> set[str]:
    """Lower-cased package names of the composer.json ``require``, platform entries left out."""
    entries = read_json(directory / "composer.json").get("require") or {}
    if not isinstance(entries, dict):
        raise CheckError("composer.json: require is not an object")
    return {name.lower() for name in entries if not PLATFORM.match(name)}


def importable(name: str, allowlist: Sequence[str], imports: Sequence[str], requires: set[str]) -> bool:
    """True when the sources may import the namespaces of the package called name."""
    if not allowed(allowlist, name):
        return False
    return not imports or (allowed(imports, name) and name.lower() in requires)


def allowed_namespaces(directory: Path, allowlist: Sequence[str], imports: Sequence[str] = ()) -> tuple[list[str], list[str], dict[str, str]]:
    """Returns (namespace prefixes, vendor segments) a source file may use, and the
    namespace prefixes of the other locked packages, mapped to their package names."""
    data = read_json(directory / "composer.json")
    prefixes = list(CORE_NAMESPACES) + autoload_namespaces(data.get("autoload")) + autoload_namespaces(data.get("autoload-dev"))
    requires = direct_requires(directory) if imports else set()
    vendors: list[str] = []
    owners: dict[str, str] = {}
    entries = lock_packages(directory)
    if entries is None:
        # No lock: recognise a package by its vendor, the only thing the globs say.
        vendors = [pattern.split("/")[0] for pattern in (imports or allowlist) if "*" not in pattern.split("/")[0]]
        if imports:
            vendors = [vendor for vendor in vendors if any(name.split("/")[0] == vendor for name in requires)]
    else:
        for entry in entries:
            name = str(entry["name"])
            if importable(name, allowlist, imports, requires):
                prefixes += autoload_namespaces(entry.get("autoload"))
            else:
                owners.update((prefix.lower(), name) for prefix in autoload_namespaces(entry.get("autoload")))
    return prefixes, vendors, owners


def owner_of(name: str, owners: Mapping[str, str]) -> str | None:
    """The locked package whose autoload namespace holds name, the longest prefix first."""
    lowered = name.lower().strip("\\")
    for prefix in sorted(owners, key=len, reverse=True):
        if lowered == prefix or lowered.startswith(prefix + "\\"):
            return owners[prefix]
    return None


def import_reason(verb: str, name: str, package: str | None, allowlist: Sequence[str], imports: Sequence[str], requires: set[str]) -> str:
    """Why a source name is not allowed, naming the locked package that holds it when there is one."""
    if package is not None and imports and allowed(allowlist, package):
        if not allowed(imports, package):
            return f"{verb} {name} from {package}, which is not in allowed-imports"
        if package.lower() not in requires:
            return f"{verb} {name} from {package}, which composer.json does not require directly"
    return f"{verb} {name}, which is not in the allowlist (the library's own, PHP core or an allowed package)"


def namespace_allowed(name: str, prefixes: Sequence[str], vendors: Sequence[str], host: Sequence[str] = ()) -> bool:
    lowered = name.lower().strip("\\")
    # A host entry matches the name or any parent of it, so ``core*`` allows ``core\\output\\html_writer``.
    segments = lowered.split("\\")
    for count in range(1, len(segments) + 1):
        if any(fnmatch.fnmatchcase("\\".join(segments[:count]), pattern) for pattern in host):
            return True
    for prefix in prefixes:
        base = prefix.lower()
        if lowered == base or lowered.startswith(base + "\\"):
            return True
    return lowered.split("\\")[0] in {vendor.replace("-", "").replace("_", "") for vendor in vendors}


def blank(chunk: str) -> str:
    """Replaces every character but the new lines with a space, so line numbers survive."""
    return re.sub(r"[^\n]", " ", chunk)


PHP_OPEN = re.compile(r"<\?(?:php(?![A-Za-z0-9_])|=)", re.IGNORECASE)
# The next thing that can hide a name in PHP code. ``#[`` is an attribute, which is code.
PHP_TOKEN = re.compile(
    r"'|\"|<<<[ \t]*(?:'(" + NAME + r")'|\"(" + NAME + r")\"|(" + NAME + r"))\r?\n|//|#(?!\[)|/\*|\?>"
)
SINGLE_QUOTE_STOP = re.compile(r"['\\]")
DOUBLE_QUOTE_STOP = re.compile(r'["\\]')


def string_end(text: str, start: int, stop: re.Pattern[str]) -> int:
    """Index after the quote that closes the string opened just before start; the end of text when it never closes."""
    position = start
    while True:
        match = stop.search(text, position)
        if match is None:
            return len(text)
        if match.group() == "\\":
            position = match.end() + 1  # skip the escaped character
        else:
            return match.end()


def mask_php(text: str) -> str:
    """Returns text with everything that is not PHP code blanked.

    Blanked: inline HTML outside ``<?php ... ?>``, single- and double-quoted
    strings, heredoc and nowdoc bodies (PHP 7.3 rules: the closing identifier
    may be indented), and ``//``, ``#`` and ``/* */`` comments. ``#[`` opens an
    attribute, which is code. New lines are kept, so line numbers survive. One
    forward pass: an unterminated string, heredoc or comment runs to the end of
    the file, so the cost is linear in the size of the file.
    """
    out: list[str] = []
    position, size = 0, len(text)
    while position < size:
        opener = PHP_OPEN.search(text, position)
        if opener is None:
            out.append(blank(text[position:]))
            break
        out.append(blank(text[position:opener.start()]))
        out.append(opener.group())
        position = opener.end()
        while position < size:
            token = PHP_TOKEN.search(text, position)
            if token is None:
                out.append(text[position:])
                position = size
                break
            out.append(text[position:token.start()])
            kind = token.group()
            if kind == "?>":
                out.append(kind)
                position = token.end()
                break
            if kind == "'":
                end = string_end(text, token.end(), SINGLE_QUOTE_STOP)
            elif kind == '"':
                end = string_end(text, token.end(), DOUBLE_QUOTE_STOP)
            elif kind == "//" or kind == "#":
                newline, close = text.find("\n", token.end()), text.find("?>", token.end())
                candidates = [index for index in (newline, close) if index != -1]
                end = min(candidates) if candidates else size
            elif kind == "/*":
                close = text.find("*/", token.end())
                end = size if close == -1 else close + 2
            else:
                label = token.group(1) or token.group(2) or token.group(3)
                closing = re.compile(r"^[ \t]*" + re.escape(label) + r"(?![A-Za-z0-9_])", re.MULTILINE).search(text, token.end())
                end = size if closing is None else closing.end()
            out.append(blank(text[token.start():end]))
            position = end
    return "".join(out)


USE_STATEMENT = re.compile(r"^[ \t]*use[ \t]+(?:function[ \t]+|const[ \t]+)?([^;(]+);", re.MULTILINE)
QUALIFIED_NAME = re.compile(r"(?<![A-Za-z0-9_\\])\\{1,2}(" + NAME + r"(?:\\{1,2}" + NAME + r")+)")


def imported_names(clause: str) -> list[str]:
    """The namespaces named by the clause of one ``use`` statement."""
    names = []
    for part in re.split(r",(?![^{]*\})", clause):
        part = re.sub(r"\s+as\s+" + NAME + r"\s*$", "", part.strip(), flags=re.IGNORECASE)
        group = re.match(r"\\?(" + NAME + r"(?:\\" + NAME + r")*)\\\{", part)
        name = group.group(1) if group else part.strip().lstrip("\\")
        if group:
            names.append(name)
        elif re.fullmatch(NAME + r"(?:\\" + NAME + r")+", name):
            names.append(name)
    return names


def scan_php(directory: Path, allowlist: Sequence[str], sources: Sequence[str], host: Sequence[str] = (), imports: Sequence[str] = ()) -> tuple[list[Hit], int]:
    prefixes, vendors, owners = allowed_namespaces(directory, allowlist, imports)
    requires = direct_requires(directory) if imports else set()
    files = sorted({path for source in sources for path in directory.glob(f"{source}/**/*.php") if path.is_file() and not path.is_symlink()})
    hits = []
    for path in files:
        try:
            text = mask_php(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue  # a binary file holds no readable name
        relative = path.relative_to(directory).as_posix()
        found: dict[tuple[int, str], str] = {}
        for match in USE_STATEMENT.finditer(text):
            number = text.count("\n", 0, match.start(1)) + 1
            for name in imported_names(match.group(1)):
                found[(number, name)] = "imports"
        for number, line in enumerate(text.splitlines(), start=1):
            if USE_STATEMENT.match(line) or re.match(r"\s*namespace\b", line):
                continue
            for match in QUALIFIED_NAME.finditer(line):
                found.setdefault((number, match.group(1).replace("\\\\", "\\")), "uses")
        for (number, name), verb in sorted(found.items()):
            if not namespace_allowed(name, prefixes, vendors, host):
                hits.append(Hit(relative, number, import_reason(verb, name, owner_of(name, owners), allowlist, imports, requires)))
    return hits, len(files)


def scan(directory: Path, allowlist: Sequence[str], sources: Sequence[str], host: Sequence[str] = (), imports: Sequence[str] = ()) -> tuple[list[Hit], int]:
    """Returns the hits and the number of files read."""
    hits = scan_composer_json(directory, allowlist) + scan_composer_lock(directory, allowlist)
    scanned = 1 + (directory / "composer.lock").is_file()
    php_hits, php_files = scan_php(directory, allowlist, sources, host, imports)
    return hits + php_hits, scanned + php_files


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


def prepare(args: argparse.Namespace) -> tuple[Path, tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    allowlist = build_allowlist(args.allowed_packages)
    imports = build_imports(args.allowed_imports)
    host = build_namespaces(args.allowed_namespaces)
    directory = resolve_directory(Path(args.workspace), args.path)
    return directory, allowlist, resolve_sources(directory, args.source_directories), host, imports


def run_plan(args: argparse.Namespace) -> int:
    dry_run = parse_bool("dry-run", args.dry_run)
    directory, allowlist, sources, host, imports = prepare(args)
    print(("would scan: " if dry_run else "plan: ") + str(directory))
    print("allowed packages: " + ", ".join(allowlist))
    print("allowed imports: " + (", ".join(imports) if imports else "every allowed package"))
    if host:
        print("allowed namespaces: " + ", ".join(host))
    print("source directories: " + (", ".join(sources) or "none"))
    return 0


def run_check(args: argparse.Namespace) -> int:
    directory, allowlist, sources, host, imports = prepare(args)
    hits, scanned = scan(directory, allowlist, sources, host, imports)
    for hit in hits:
        print(hit.render())
    write_summary(args.summary_file, hits, scanned)
    write_outputs(args.github_output, {"violations": str(len(hits)), "scanned-files": str(scanned)})
    print(f"{len(hits)} violations in {scanned} files")
    if hits:
        raise CheckError(f"{len(hits)} violations of the allowlist; see the list above")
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
        sub.add_argument("--allowed-packages", default="")
        sub.add_argument("--allowed-imports", default="")
        sub.add_argument("--allowed-namespaces", default="")
        sub.add_argument("--source-directories", default="src, classes")
        sub.add_argument("--github-output", default="")
        if name == "plan":
            sub.add_argument("--dry-run", default="false")
        else:
            sub.add_argument("--summary-file", default="")
    return root


if __name__ == "__main__":
    sys.exit(main())
