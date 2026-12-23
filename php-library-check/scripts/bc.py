"""Backward-compatibility check of a PHP library, restricted to @api symbols.

Two subcommands, both called by action.yml:

  plan  validates the bc-check, bc-baseline and bc-mode inputs and prints
        what the check would do. Writes nothing and runs no tool, so a dry
        run can call it.
  run   resolves the baseline tag, derives the mode, installs
        roave/backward-compatibility-check in an isolated directory under
        RUNNER_TEMP (never in the vendor directory of the library), compares
        the baseline with HEAD, keeps only the breaks of a class, interface,
        trait or enum that is tagged @api in the baseline sources, writes the
        report (a file, the job summary and the step outputs) and sets the
        exit code from the mode.

roave reads the classes of each side from a composer install of that side.
With bc-dev-dependencies true (the default) the install includes require-dev,
so a class that extends one of a development dependency (a conformance kit
that extends PHPUnit's TestCase) is compared; without it roave cannot locate
the parent and lists the class under Skipped, unchecked.

A development dependency that ships class stubs without autoload rules (a
stubs package that PHPStan scans, such as the stubs of a host platform) leaves
the classes that extend those stubs Skipped even with require-dev.
bc-extra-classmap names such a package and paths inside it: the run copies
those paths from the vendor directory the library installed into a package of
its own under the work directory, with the same name and version and a
classmap over the paths, and points roave's composer installs at it through a
path repository in a Composer home of its own (the global auth.json is linked,
not copied). Each side then installs that copy and roave locates the stubs.

Baseline: the explicit bc-baseline, or the latest published tag of the library
read from the git tags, sorted by semantic version. While no stable tag
exists, that is the latest pre-release tag; once a stable tag exists, the
latest stable tag. Mode: auto is report while the baseline is a pre-release
and block when it is a stable release.

  report  runs, writes the report and never fails the job because of a break
  block   fails the job on any @api break

A failure of the tool itself (the install, a baseline that cannot be read,
roave exiting with another status than "no break" or "breaks found") fails
the job in both modes: report mode hides breaks from the exit code, never an
error. It says nothing about the library, so it is told apart from a break by
the bc-result output (pass, break or error), by its own annotation and in the
report. A caller reads an empty bc-result of a failed job as error: the job
stopped before this script could write it.

Standard library only. Run as ``python3 -I``.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

# roave/backward-compatibility-check 8.19 is the last series that runs on
# PHP 8.3, 8.4 and 8.5; later series need PHP 8.4 or newer.
ROAVE_PACKAGE = "roave/backward-compatibility-check"
ROAVE_CONSTRAINT = "~8.19.0"
# Advisories that Composer would otherwise block in the temporary roave
# project. roave 8.19 requires azjezz/psl ^4.2.1, and every 4.x release is
# affected by this one; the fixed releases (6.4.0 and later) need PHP 8.4.
# It concerns temporary files that other local users could read: the check
# runs on a single-user, ephemeral runner and only reads source code.
ROAVE_AUDIT_IGNORE = {
    "PKSA-m8t6-hj2n-hhkz": "azjezz/psl create_temporary_file(): roave 8.19 needs psl 4.x; "
    "the check runs on a single-user, ephemeral runner",
}
ROAVE_BINARY = Path("vendor") / "bin" / "roave-backward-compatibility-check"
# Exit status of roave: 0 no break, 3 backward-incompatible changes found.
ROAVE_EXIT_OK = 0
ROAVE_EXIT_BREAKS = 3
BC_MODES = ("auto", "report", "block")
SEMVER_RE = re.compile(
    r"v?(?P<major>0|[1-9][0-9]*)\.(?P<minor>0|[1-9][0-9]*)\.(?P<patch>0|[1-9][0-9]*)"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?"
)
# A git ref name that cannot be read as an option or climb out of the ref
# namespace.
BASELINE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]{0,127}")
SECTION_RE = re.compile(r"# (Added|Changed|Removed|Skipped)\s*")
BREAK_LINE_RE = re.compile(r"\s*- \[BC\] .+")
# The class that a roave line talks about: "Fx\Api#method()", "Fx\Api::CONST",
# "of class Fx\Plain", "Class Fx\Gone was removed". The leftmost match wins.
OWNER_RE = re.compile(
    r"(?P<member>\\?[A-Za-z_][A-Za-z0-9_\\]*)(?:#|::)"
    r"|\b(?:[Cc]lass|[Ii]nterface|[Tt]rait|[Ee]num)\s+(?P<keyword>\\?[A-Za-z_][A-Za-z0-9_\\]*)"
)
NAMESPACE_RE = re.compile(r"^[ \t]*namespace\s+([A-Za-z0-9_\\]+)\s*[;{]", re.MULTILINE)
DECLARATION_RE = re.compile(
    r"^[ \t]*(?P<inline>/\*\*(?:(?!\*/)[^\n])*\*/[ \t]*)?"
    r"(?:(?:abstract|final|readonly)\s+)*(?:class|interface|trait|enum)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\b",
    re.MULTILINE,
)
# A Composer package name, and a path inside a package for bc-extra-classmap.
# Separators are mandatory inside the repeated group, so a match never backtracks
# over the ways of splitting one run of characters.
PACKAGE_RE = re.compile(r"[a-z0-9]+(?:(?:[_.]|-{1,2})[a-z0-9]+)*/[a-z0-9]+(?:(?:[_.]|-{1,2})[a-z0-9]+)*")
PACKAGE_PATH_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")
API_TAG_RE = re.compile(r"(?:^[ \t]*\*?|/\*\*)[ \t]*@api(?![\w-])", re.MULTILINE)
NOT_A_NAME = frozenset({"extends", "implements"})


class BcError(Exception):
    """A finding that stops the check; the message names the input or the cause."""


@dataclass(frozen=True)
class Options:
    check: bool
    baseline: str
    mode: str
    dev_dependencies: bool = True
    extra_classmap: tuple[tuple[str, tuple[str, ...]], ...] = ()


def parse_bool(name: str, value: str) -> bool:
    if value not in ("true", "false"):
        raise BcError(f"{name} must be true or false, got {value!r}")
    return value == "true"


def parse_extra_classmap(value: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """bc-extra-classmap: one "vendor/package:path" per line, a path inside the package.

    Lines of one package are merged, in order. A path is relative, with no
    "." or ".." segment.
    """
    packages: dict[str, list[str]] = {}
    for raw in value.splitlines():
        line = raw.strip()
        if not line:
            continue
        package, separator, path = line.partition(":")
        path = path.rstrip("/")
        segments = path.split("/")
        if (
            not separator
            or not PACKAGE_RE.fullmatch(package)
            or not PACKAGE_PATH_RE.fullmatch(path)
            or any(segment in (".", "..") for segment in segments)
        ):
            raise BcError(f"bc-extra-classmap lines must read vendor/package:relative/path, got {line!r}")
        packages.setdefault(package, [])
        if path not in packages[package]:
            packages[package].append(path)
    return tuple((package, tuple(paths)) for package, paths in packages.items())


def parse_options(
    check: str, baseline: str, mode: str, dev_dependencies: str = "true", extra_classmap: str = ""
) -> Options:
    """Validates the inputs; bc-baseline, bc-mode, bc-dev-dependencies and bc-extra-classmap need bc-check true."""
    enabled = parse_bool("bc-check", check)
    dev = parse_bool("bc-dev-dependencies", dev_dependencies)
    classmap = parse_extra_classmap(extra_classmap)
    if mode not in BC_MODES:
        raise BcError(f"bc-mode must be one of {', '.join(BC_MODES)}, got {mode!r}")
    if baseline and (not BASELINE_RE.fullmatch(baseline) or ".." in baseline or baseline.endswith((".lock", "/"))):
        raise BcError(f"bc-baseline must be a tag or a ref name without '..', got {baseline!r}")
    if not enabled and (baseline or mode != "auto" or not dev or classmap):
        raise BcError("bc-baseline, bc-mode, bc-dev-dependencies and bc-extra-classmap need bc-check true")
    if classmap and not dev:
        raise BcError("bc-extra-classmap needs bc-dev-dependencies true: the stubs are development dependencies")
    return Options(enabled, baseline, mode, dev, classmap)


def parse_semver(tag: str) -> tuple | None:
    """Returns the sort key of a semantic version tag, or None for another tag.

    The key follows semver precedence: a pre-release sorts below its release,
    numeric identifiers compare as numbers and sort below alphanumeric ones.
    """
    match = SEMVER_RE.fullmatch(tag)
    if not match:
        return None
    identifiers = ()
    if match.group("pre"):
        identifiers = tuple(
            (0, int(part), "") if part.isdigit() else (1, 0, part) for part in match.group("pre").split(".")
        )
    release = 0 if match.group("pre") else 1
    return (int(match.group("major")), int(match.group("minor")), int(match.group("patch")), release, identifiers)


def is_prerelease(tag: str) -> bool:
    match = SEMVER_RE.fullmatch(tag)
    return bool(match and match.group("pre"))


def pick_baseline(tags: Sequence[str]) -> str:
    """The baseline tag.

    When the highest MAJOR has a stable release, the highest stable tag of that
    MAJOR: a later pre-release does not move the baseline away from the release
    that carries the support promise. Otherwise, the highest tag by semantic
    version precedence (a pre-release sorts below its release), so a MAJOR still
    under development compares with its latest pre-release.
    """
    versions = [(parse_semver(tag), tag) for tag in tags]
    versions = [(key, tag) for key, tag in versions if key is not None]
    if not versions:
        raise BcError(
            "no semantic version tag (vX.Y.Z or vX.Y.Z-rc.N) found: check out with fetch-depth: 0 "
            "(or fetch the tags), or set bc-baseline"
        )
    top_major = max(versions)[0][0]
    stable = [(key, tag) for key, tag in versions if key[0] == top_major and not is_prerelease(tag)]
    return max(stable or versions)[1]


def derive_mode(baseline: str, requested: str) -> str:
    """report or block: auto follows the baseline (pre-release reports, stable blocks)."""
    if requested in ("report", "block"):
        return requested
    if parse_semver(baseline) is None:
        raise BcError(f"bc-mode auto cannot tell whether {baseline!r} is a release: set bc-mode to report or block")
    return "report" if is_prerelease(baseline) else "block"


def git(repo: Path, *args: str, binary: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False, text=not binary)


def list_tags(repo: Path) -> list[str]:
    result = git(repo, "tag", "--list")
    if result.returncode != 0:
        raise BcError(f"git tag --list failed: {result.stderr.strip()}")
    return result.stdout.split()


def resolve_baseline(repo: Path, baseline: str) -> str:
    """The baseline ref to compare with: the explicit one, which must exist, or the latest published tag."""
    if not baseline:
        return pick_baseline(list_tags(repo))
    found = git(repo, "rev-parse", "--verify", "--quiet", f"{baseline}^{{commit}}")
    if found.returncode != 0:
        raise BcError(f"bc-baseline {baseline!r} is not a tag or ref of the checkout (fetch the tags)")
    return baseline


def check_repository(repo: Path) -> None:
    top = git(repo, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise BcError(f"{repo} is not inside a git checkout")
    if Path(top.stdout.strip()).resolve() != repo.resolve():
        raise BcError("the BC check needs the library at the root of its repository (path must be the git top level)")


def baseline_php_sources(repo: Path, ref: str) -> dict[str, str]:
    """Reads the .php files of the baseline tree (outside vendor/) from git, in memory."""
    result = git(repo, "archive", "--format=tar", ref, binary=True)
    if result.returncode != 0:
        raise BcError(f"git archive {ref} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    sources: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
        for member in archive:
            if not member.isfile() or not member.name.endswith(".php"):
                continue
            if member.name.startswith("vendor/") or "/vendor/" in member.name:
                continue
            handle = archive.extractfile(member)
            if handle is not None:
                sources[member.name] = handle.read().decode("utf-8", "replace")
    return sources


def blank_attributes(text: str) -> str:
    """Replaces each single-line PHP attribute (#[...]) with spaces of the same length.

    Done with a bracket-depth scan instead of a regular expression: the text is
    supplied by the pull request, and a nested-quantifier pattern over it can
    backtrack without bound. Each character is read at most once; an attribute
    that does not close on its line is left alone and the scan resumes after
    that line. Offsets are kept, so positions found later still index the
    original text.
    """
    pieces: list[str] = []
    position = 0
    while True:
        start = text.find("#[", position)
        if start < 0:
            break
        line_end = text.find("\n", start)
        if line_end < 0:
            line_end = len(text)
        depth, end = 0, -1
        for index in range(start + 1, line_end):
            char = text[index]
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        if end < 0:
            pieces.append(text[position:line_end])
            position = line_end
            continue
        pieces.append(text[position:start])
        pieces.append(" " * (end - start))
        position = end
    pieces.append(text[position:])
    return "".join(pieces)


def api_symbols(sources: Mapping[str, str]) -> set[str]:
    """Fully qualified names of the classes, interfaces, traits and enums tagged @api in their docblock."""
    tagged: set[str] = set()
    for raw in sources.values():
        text = blank_attributes(raw)
        namespaces = [(match.start(), match.group(1)) for match in NAMESPACE_RE.finditer(text)]
        for match in DECLARATION_RE.finditer(text):
            if match.group("name") in NOT_A_NAME:
                continue
            doc = match.group("inline") or docblock_before(text[: match.start()])
            if not doc or not API_TAG_RE.search(doc):
                continue
            namespace = ""
            for position, name in namespaces:
                if position < match.start():
                    namespace = name
            tagged.add(f"{namespace}\\{match.group('name')}" if namespace else match.group("name"))
    return tagged


def docblock_before(text: str) -> str:
    """The docblock that ends right before the end of text (attributes and blank lines aside), or ''."""
    stripped = text.rstrip()
    if not stripped.endswith("*/"):
        return ""
    start = stripped.rfind("/*")
    return stripped[start:] if stripped.startswith("/**", start) else ""


def owner_class(line: str) -> str | None:
    """The class, interface, trait or enum that a roave line is about, without a leading backslash."""
    match = OWNER_RE.search(line)
    if not match:
        return None
    return (match.group("member") or match.group("keyword")).lstrip("\\")


@dataclass(frozen=True)
class Filtered:
    sections: dict[str, list[str]]
    kept: int
    dropped: int


def filter_roave_output(output: str, api: set[str]) -> Filtered:
    """Keeps the [BC] lines of Added, Changed and Removed whose class is tagged @api.

    A line that names no class cannot be proven outside @api, so it is kept
    and marked. Lines of the Skipped section and every other line (the log of
    the tool, banners) are ignored.
    """
    sections: dict[str, list[str]] = {}
    section, kept, dropped = "", 0, 0
    for raw in output.splitlines():
        header = SECTION_RE.fullmatch(raw)
        if header:
            section = header.group(1)
            continue
        if section in ("", "Skipped") or not BREAK_LINE_RE.fullmatch(raw):
            continue
        line = raw.strip()
        owner = owner_class(line)
        if owner is None:
            line = f"{line} (class not identified)"
        elif owner not in api:
            dropped += 1
            continue
        sections.setdefault(section, []).append(line)
        kept += 1
    return Filtered(sections, kept, dropped)


def render_report(baseline: str, mode: str, filtered: Filtered) -> str:
    lines = [
        "## Backward-compatibility check (@api)",
        "",
        f"Baseline: `{baseline}`. Mode: {mode}"
        + (" (reports, does not fail the job)." if mode == "report" else " (any @api break fails the job)."),
        f"@api breaks: {filtered.kept}.",
        "",
    ]
    if filtered.kept == 0:
        lines.append("No break of an @api symbol.")
    for section in ("Added", "Changed", "Removed"):
        if section in filtered.sections:
            lines += [f"### {section}", "", *filtered.sections[section], ""]
    if filtered.dropped:
        lines += ["", f"{filtered.dropped} break(s) of symbols that are not tagged @api were left out."]
    return "\n".join(lines).rstrip() + "\n"


def write_outputs(path: str, values: Mapping[str, str]) -> None:
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            if "\n" not in value:
                handle.write(f"{key}={value}\n")
                continue
            delimiter = f"EOF_{hashlib.sha256(value.encode('utf-8')).hexdigest()}"
            handle.write(f"{key}<<{delimiter}\n{value}\n{delimiter}\n")


def append_summary(path: str, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def install_roave(work: Path) -> Path:
    """composer require roave in its own project under work; returns the project directory."""
    project = work / "roave"
    project.mkdir(parents=True, exist_ok=True)
    (project / "composer.json").write_text(
        json.dumps(
            {
                "name": "php-library-check/roave",
                "type": "project",
                "config": {"allow-plugins": False, "audit": {"ignore": ROAVE_AUDIT_IGNORE}},
            }
        ),
        encoding="utf-8",
    )
    command = [
        "composer", "require", "--no-interaction", "--no-progress", "--working-dir", str(project),
        f"{ROAVE_PACKAGE}:{ROAVE_CONSTRAINT}",
    ]
    print(f"::group::{' '.join(command)}", flush=True)
    result = subprocess.run(command, check=False)
    print("::endgroup::", flush=True)
    if result.returncode != 0 or not (project / ROAVE_BINARY).is_file():
        raise BcError(f"installing {ROAVE_PACKAGE}:{ROAVE_CONSTRAINT} failed with exit code {result.returncode}")
    return project


def escape_data(value: str) -> str:
    """The message of a workflow command: "%" and line breaks escaped, so that it stays one command."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def print_untrusted(text: str) -> None:
    """Prints text derived from the output of a tool with the workflow commands stopped.

    No line of it can then run as a workflow command (an annotation, a mask,
    a group). The token is random for each call, so the text cannot end the
    pause itself.
    """
    token = os.urandom(16).hex()
    print(f"::stop-commands::{token}", flush=True)
    print(text, flush=True)
    print(f"::{token}::", flush=True)


def installed_packages(vendor: Path) -> dict[str, dict]:
    """The packages of vendor/composer/installed.json, by name (format 1 and 2)."""
    path = vendor / "composer" / "installed.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BcError(f"bc-extra-classmap reads {path}, which could not be read: {error}") from None
    packages = data.get("packages", []) if isinstance(data, dict) else data
    return {entry["name"]: entry for entry in packages if isinstance(entry, dict) and isinstance(entry.get("name"), str)}


def build_classmap_packages(
    vendor: Path, entries: Sequence[tuple[str, Sequence[str]]], base: Path
) -> list[Path]:
    """Copies the named paths of each package into base/<package>, with a composer.json of
    the same name and version whose autoload is a classmap over those paths."""
    installed = installed_packages(vendor)
    directories = []
    for package, paths in entries:
        info = installed.get(package)
        if info is None or not isinstance(info.get("version"), str):
            raise BcError(f"bc-extra-classmap names {package}, which is not installed in {vendor}")
        source = (vendor / package).resolve()
        target = base / package
        if target.exists():
            shutil.rmtree(target)
        for path in paths:
            origin = (source / path).resolve()
            if origin != source and source not in origin.parents:
                raise BcError(f"bc-extra-classmap path {package}:{path} leaves the package")
            if not origin.is_dir() and not origin.is_file():
                raise BcError(f"bc-extra-classmap path {package}:{path} does not exist in {source}")
            destination = target / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            if origin.is_dir():
                for entry in origin.rglob("*"):
                    if entry.is_symlink():
                        raise BcError(f"bc-extra-classmap path {package}:{path} holds a link, {entry.relative_to(source)}")
                shutil.copytree(origin, destination, symlinks=True)
            else:
                shutil.copy2(origin, destination)
        manifest = {
            "name": package,
            "version": info["version"],
            "type": "library",
            "autoload": {"classmap": list(paths)},
        }
        if "license" in info:
            manifest["license"] = info["license"]
        (target / "composer.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        directories.append(target)
    return directories


def global_config(env: Mapping[str, str], key: str) -> str:
    """A value of Composer's global config (home, cache-dir), or an empty string."""
    try:
        return subprocess.run(
            ["composer", "config", "--global", key], capture_output=True, text=True, check=False, env=dict(env)
        ).stdout.strip()
    except OSError:
        return ""


def classmap_environment(work: Path, packages: Sequence[Path]) -> dict[str, str]:
    """A Composer home whose config.json adds a path repository for each package,
    before the repositories of the runner's global config.

    The download cache stays the one of the runner, and the global auth.json is
    linked into the new home, so that private dependencies still install.
    """
    current = os.environ.copy()
    home = work / "classmap-home"
    home.mkdir(parents=True, exist_ok=True)
    # Composer's own answer: COMPOSER_HOME, ~/.composer or the XDG directory.
    original = Path(global_config(current, "home") or current.get("COMPOSER_HOME") or Path.home() / ".composer")
    cache = global_config(current, "cache-dir")
    auth = original / "auth.json"
    link = home / "auth.json"
    try:
        if link.is_symlink() or link.exists():
            link.unlink()
        if auth.is_file():
            link.symlink_to(auth)
    except OSError as error:
        raise BcError(f"bc-extra-classmap could not link the global auth.json: {error}") from None
    # canonical false: a side whose constraint the copy does not satisfy installs
    # the package from the other repositories (its classes are then Skipped
    # there) instead of failing.
    repositories: list = [
        {"type": "path", "url": str(path), "canonical": False, "options": {"symlink": False}} for path in packages
    ]
    # The repositories of the runner's global config stay, after the copies, so
    # that the copies win and nothing else changes.
    try:
        existing = json.loads((original / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        existing = {}
    kept = existing.get("repositories") if isinstance(existing, dict) else None
    if isinstance(kept, list):
        repositories.extend(kept)
    elif isinstance(kept, dict):
        repositories.extend(entry if isinstance(entry, dict) else {name: entry} for name, entry in kept.items())
    (home / "config.json").write_text(json.dumps({"repositories": repositories}, indent=2) + "\n", encoding="utf-8")
    environment = {**current, "COMPOSER_HOME": str(home)}
    if cache:
        environment["COMPOSER_CACHE_DIR"] = cache
    return environment


def run_roave(
    project: Path, repo: Path, baseline: str, dev_dependencies: bool = True, env: Mapping[str, str] | None = None
) -> tuple[int, str]:
    command = ["php", str(project / ROAVE_BINARY), f"--from={baseline}", "--to=HEAD", "--format=markdown"]
    if dev_dependencies:
        command.append("--install-development-dependencies")
    print(f"::group::{' '.join(command)}", flush=True)
    result = subprocess.run(
        command, cwd=repo, capture_output=True, text=True, check=False, env=dict(env) if env is not None else None
    )
    print_untrusted(result.stdout + result.stderr)
    print("::endgroup::", flush=True)
    return result.returncode, result.stdout


def command_plan(args: argparse.Namespace) -> int:
    options = parse_options(args.bc_check, args.bc_baseline, args.bc_mode, args.bc_dev_dependencies, getattr(args, "bc_extra_classmap", ""))
    if not options.check:
        print("BC check: off.")
        return 0
    baseline = options.baseline or "the latest published tag (read from the git tags at run time)"
    if options.mode != "auto":
        mode = options.mode
    elif options.baseline and parse_semver(options.baseline):
        mode = derive_mode(options.baseline, "auto")
    else:
        mode = "report while the baseline is a pre-release, block once it is a stable release"
    verb = "Would run" if args.dry_run == "true" else "Will run"
    dev = "with" if options.dev_dependencies else "without"
    print(f"{verb} the @api BC check: baseline {baseline}, mode {mode}; {ROAVE_PACKAGE}:{ROAVE_CONSTRAINT} in a temporary directory, {dev} the require-dev dependencies of each side.")
    for package, paths in options.extra_classmap:
        print(f"{verb} with a classmap over {', '.join(paths)} of {package}, copied from the installed package into a path repository.")
    return 0


def command_run(args: argparse.Namespace) -> int:
    options = parse_options(args.bc_check, args.bc_baseline, args.bc_mode, args.bc_dev_dependencies, getattr(args, "bc_extra_classmap", ""))
    if not options.check:
        return 0
    repo = Path(args.repo).resolve()
    work = Path(args.work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    report_path = work / "bc-report.md"
    # Published before roave runs, so that a later failure of the tool still
    # says which mode the check was in. A caller gates on this output (the
    # php-library-ci workflow requires the bc-report job in block mode), and
    # "unknown" below keeps that gate closed when the mode never resolved.
    resolved_mode = "unknown"
    try:
        check_repository(repo)
        baseline = resolve_baseline(repo, options.baseline)
        mode = derive_mode(baseline, options.mode)
        resolved_mode = mode
        write_outputs(args.github_output, {"bc-baseline": baseline, "bc-mode": mode})
        print(f"BC baseline: {baseline}. Mode: {mode}.", flush=True)
        api = api_symbols(baseline_php_sources(repo, baseline))
        if options.extra_classmap:
            packages = build_classmap_packages(repo / "vendor", options.extra_classmap, work / "classmap-packages")
            environment = classmap_environment(work, packages)
            status, output = run_roave(install_roave(work), repo, baseline, options.dev_dependencies, env=environment)
        else:
            status, output = run_roave(install_roave(work), repo, baseline, options.dev_dependencies)
        if status not in (ROAVE_EXIT_OK, ROAVE_EXIT_BREAKS):
            raise BcError(f"{ROAVE_PACKAGE} failed with exit code {status}")
    except BcError as error:
        message = f"The BC check could not run: {error}"
        report_path.write_text(
            f"## Backward-compatibility check (@api)\n\nResult: tool error, not a break. {message}\n", encoding="utf-8"
        )
        append_summary(args.summary_file, report_path.read_text(encoding="utf-8"))
        # bc-mode was written above when it resolved; "unknown" marks a failure
        # before that, and a gate reads anything but "report" as required.
        values = {"bc-report": str(report_path), "bc-result": "error"}
        if resolved_mode == "unknown":
            values["bc-mode"] = "unknown"
        write_outputs(args.github_output, values)
        print(f"::error title=BC check: tool error, not a break::{escape_data(message)}", flush=True)
        return 1
    filtered = filter_roave_output(output, api)
    report = render_report(baseline, mode, filtered)
    report_path.write_text(report, encoding="utf-8")
    append_summary(args.summary_file, report)
    write_outputs(args.github_output, {
        "bc-report": str(report_path), "bc-breaks": str(filtered.kept), "bc-result": "break" if filtered.kept else "pass",
    })
    print_untrusted(report)
    if filtered.kept and mode == "block":
        print(f"::error title=BC check: break::{filtered.kept} @api break(s) against {baseline}", flush=True)
        return 1
    if filtered.kept:
        print(f"::warning::{filtered.kept} @api break(s) against {baseline} (report mode: the job does not fail)", flush=True)
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    run = sub.add_parser("run")
    for command in (plan, run):
        command.add_argument("--bc-check", default="false")
        command.add_argument("--bc-baseline", default="")
        command.add_argument("--bc-mode", default="auto")
        command.add_argument("--bc-dev-dependencies", default="true")
        command.add_argument("--bc-extra-classmap", default="")
    plan.add_argument("--dry-run", default="false")
    run.add_argument("--repo", required=True)
    run.add_argument("--work-dir", required=True)
    run.add_argument("--summary-file", default="")
    run.add_argument("--github-output", default="")
    return root


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return {"plan": command_plan, "run": command_run}[args.command](args)
    except BcError as error:
        print(f"::error::{escape_data(str(error))}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
