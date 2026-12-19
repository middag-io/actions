"""Fails when a repository's source names a domain outside its allowlist.

Two subcommands, both called by action.yml:

  plan  validates the inputs and prints what the check would scan. Writes
        nothing else; a dry run stops here.
  run   scans the files and prints every hit as ``file:line: reason``.

What is read: every text file under the scanned paths, whatever its kind.
Code, tests, fixtures, documentation and comments are all read the same way,
because a domain that identifies a running installation is as real in a
docblock as in an assignment.

What is extracted from a line:

  * the host of a URL (``scheme://host``), the port and the credentials
    dropped;
  * the domain of an e-mail address.

A bare host written without a scheme is NOT extracted: a hostname and an
ordinary dotted word cannot be told apart without guessing, and the guess
costs more false hits than the rule is worth.

A host passes when the allowlist file holds it, as an exact name or as a
``*.suffix`` entry, or when one of the three built-in classes below accepts
it. Everything else fails. The check never carries a list of names to look
for: it does not know what it is keeping out, only what it lets through, so
the component stays readable by anyone and names nobody.

Built-in classes, each switched off with its own input:

  reserved      the namespaces reserved for documentation and testing
                (RFC 2606 and RFC 6761): ``example.com``, ``example.net``,
                ``example.org``, and anything under ``.example``, ``.test``,
                ``.invalid`` or ``.localhost``, plus ``localhost`` itself, and
                the special-use names of RFC 6762 (``.local``) and RFC 9476
                (``.alt``), which resolve only on the machine or the link that
                reads them;
  single-label  a host with no dot (``db``, ``smocker``, ``x``): it cannot be
                a registered name, so it identifies nothing outside the
                machine that reads it;
  private-ip    an IP literal that no public host answers on: loopback, the
                RFC 1918 ranges, link-local, this-host and the RFC 5737
                documentation ranges. A public IP literal is NOT in the
                class: it addresses a real machine, exactly what the check
                is for.

Standard library only. Run as ``python3 -I``.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

# scheme://[user[:password]@]host[:port]. The slashes may be JSON-escaped
# (``https:\/\/host``, what PHP's json_encode writes by default). The host is
# the whole run of host characters, non-ASCII letters and ``_`` included, so
# an IDN or a malformed name is read whole and never cut down to a prefix
# that looks like a single label. The credentials never span a ``/``, ``?``
# or ``#``: ``https://host?to=a@example.org`` is read as ``host``.
URL_HOST = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*):(?:\\?/){2}(?:[^/?#\\\s'\"`<>@]*@)?([\w.~%\[\]:-]+)")
EMAIL_DOMAIN = re.compile(r"[A-Za-z0-9._%+-]+@([\w-]+(?:\.[\w-]+)+)")
# A name ends in a top-level label of two or more letters, or an IDNA one
# (``xn--...``): that is what a domain looks like. It keeps out what the two
# patterns above also match and no one can reach: a scoped package with its
# version (``@scope/name@1.2.3``) and a dotted number.
DOMAIN_TAIL = re.compile(r"\.(?:[^\W\d_]{2,}|xn--[a-z0-9-]+)$")
# The start of the domain of an e-mail-shaped asset name: ``icon@2x.png``,
# ``logo@1.5x.webp``. A retina variant, not an address.
RETINA_LABEL = re.compile(r"^\d+(?:\.\d+)?x\.")

RESERVED_SUFFIXES = (
    ".example", ".test", ".invalid", ".localhost",
    ".example.com", ".example.net", ".example.org",
    # Special-use names that resolve only on the machine or the link that
    # reads them, so they name nothing on the public Internet either:
    # RFC 6762 (.local) and RFC 9476 (.alt).
    ".local", ".alt",
)
RESERVED_NAMES = ("example.com", "example.net", "example.org", "localhost")

# Paths a source scan never reads: installed dependencies, build output and
# the lock files a package manager writes are not the repository's own text.
# ``.git`` and the lock files match at any depth. The dependency and build
# folders match only beside a package manifest (composer.json or
# package.json), where a package manager or a build writes them: a fixture
# folder that happens to be called ``vendor`` or ``dist`` is still read.
DEFAULT_EXCLUDES = (
    ".git",
    "package-lock.json", "composer.lock", "yarn.lock", "pnpm-lock.yaml",
)
MANIFEST_EXCLUDES = ("node_modules", "vendor", "dist", "build", "coverage")
MANIFESTS = ("composer.json", "package.json")

# Suffixes of files that hold no readable source.
BINARY_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".bmp", ".svgz",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".jar", ".phar",
    ".pdf", ".mp4", ".mp3", ".mov", ".wasm", ".so", ".dylib", ".dll",
)

EXIT_FAILED = 1
EXIT_INPUT = 2

# The same sentence in the log, in the job summary and in a local hook: the
# person who reads the terminal and the person who reads the pull request see
# one message, and it says what to write instead.
SUGGESTION = "use a reserved one: example.org, example.com, *.test, *.invalid"
SUGGESTION_IP = "use a documentation address: 203.0.113.0/24, 198.51.100.0/24, 192.0.2.0/24"


@dataclass(frozen=True)
class Hit:
    """One host the allowlist does not hold, where it was written."""

    path: str
    line: int
    column: int
    host: str
    reason: str

    @property
    def suggestion(self) -> str:
        return SUGGESTION_IP if is_ip(self.host) else SUGGESTION

    def annotation(self) -> str:
        return (
            f"::error file={self.path},line={self.line},col={self.column}::"
            f"{self.host} {self.reason}. {self.suggestion[0].upper()}{self.suggestion[1:]}."
        )

    def plain(self) -> str:
        return f"{self.path}:{self.line}: {self.host} {self.reason} -> {self.suggestion}"


class InputError(Exception):
    """An input the caller must fix before the check can run."""


def die(message: str, output_format: str = "github") -> None:
    print(f"::error::{message}" if output_format == "github" else message, file=sys.stderr)
    raise SystemExit(EXIT_INPUT)


def boolean(name: str, value: str) -> bool:
    if value in ("true", "false"):
        return value == "true"
    raise InputError(f"{name} must be true or false, got {value!r}")


def split_lines(value: str) -> list[str]:
    return [line.strip() for line in value.splitlines() if line.strip()]


def read_allowlist(path: Path) -> list[str]:
    """Reads the allowlist file: one entry a line, ``#`` starts a comment.

    An entry is a host (``docs.example-vendor.com``) or a suffix
    (``*.example-vendor.com``, which covers the subdomains but not the name
    itself). The text after a ``#`` is the reason the entry is there, which
    the file keeps next to the entry and this script ignores.
    """
    if not path.is_file():
        raise InputError(f"allowlist file not found: {path}")
    entries: list[str] = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line, _, reason = raw.partition("#")
        line = line.strip()
        if not line:
            continue
        if line.lower() != line:
            raise InputError(f"{path}:{number}: allowlist entry must be lower case: {line}")
        if " " in line:
            raise InputError(f"{path}:{number}: allowlist entry must be one host or *.suffix: {line}")
        if line.startswith("*.") and "." not in line[2:]:
            raise InputError(f"{path}:{number}: a suffix entry must name a domain, not a top-level one: {line}")
        if not reason.strip():
            raise InputError(f"{path}:{number}: allowlist entry needs its reason after a #: {line}")
        entries.append(line)
    if not entries:
        raise InputError(f"{path}: allowlist file holds no entry")
    return entries


def normalise(host: str) -> str:
    """Lower-cases a host and drops the port, the brackets of an IPv6 literal
    and a trailing root dot; an internationalised name becomes its IDNA form,
    the one the allowlist holds. Returns an empty string for what is left
    over."""
    host = host.strip().lower().rstrip(".")
    if host.startswith("["):
        host = host.partition("]")[0][1:]
    elif host.count(":") == 1:
        host = host.partition(":")[0]
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            pass  # read as written: a name that is not valid IDNA still fails
    return host


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def is_private_ip(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    documentation = (
        ipaddress.ip_network("192.0.2.0/24"),
        ipaddress.ip_network("198.51.100.0/24"),
        ipaddress.ip_network("203.0.113.0/24"),
        ipaddress.ip_network("2001:db8::/32"),
    )
    if any(address in network for network in documentation):
        return True
    return bool(
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_unspecified
    )


def is_reserved(host: str) -> bool:
    return host in RESERVED_NAMES or host.endswith(RESERVED_SUFFIXES)


class Allowlist:
    """The caller's entries plus the built-in classes it did not switch off."""

    def __init__(
        self,
        entries: Sequence[str],
        *,
        reserved: bool = True,
        single_label: bool = True,
        private_ip: bool = True,
    ) -> None:
        self.names = {entry for entry in entries if not entry.startswith("*.")}
        self.suffixes = tuple(entry[1:] for entry in entries if entry.startswith("*."))
        self.reserved = reserved
        self.single_label = single_label
        self.private_ip = private_ip

    def allows(self, host: str) -> bool:
        if host in self.names or host.endswith(self.suffixes):
            return True
        if self.reserved and is_reserved(host):
            return True
        if is_ip(host):
            return self.private_ip and is_private_ip(host)
        return self.single_label and "." not in host

    @staticmethod
    def reason(host: str) -> str:
        if is_ip(host):
            return "is a public IP literal and is not in the allowlist"
        if "." not in host:
            return "is a single-label host and is not in the allowlist"
        return "is not an allowed domain"


def is_host(host: str) -> bool:
    """A single label, an IP literal, or a name that ends in a letters-only
    top-level label. Anything else is not a host this check can read."""
    if not host:
        return False
    if "." not in host:
        return True
    return bool(is_ip(host) or DOMAIN_TAIL.search(host))


def hosts_in(line: str) -> list[tuple[str, int]]:
    """Every host of the line with the column it starts at, counted from one:
    the hosts of its URLs, then the domains of the e-mail addresses in what is
    left. A URL is blanked before the e-mail pattern runs, so the credentials
    of ``scheme://user:password@host`` are not read a second time as an
    address."""
    found: list[tuple[str, int]] = []
    blanked = list(line)
    for match in URL_HOST.finditer(line):
        found.append((match.group(1), match.start(1) + 1))
        for index in range(match.start(), match.end()):
            blanked[index] = " "
    for match in EMAIL_DOMAIN.finditer("".join(blanked)):
        if RETINA_LABEL.match(match.group(1)):
            continue
        found.append((match.group(1), match.start(1) + 1))
    return [(host, column) for host, column in ((normalise(raw), col) for raw, col in found) if is_host(host)]


def excluded(relative: Path, excludes: Sequence[str], root: Path | None = None) -> bool:
    parts = relative.parts
    text = relative.as_posix()
    if any(entry in parts or text == entry or text.startswith(f"{entry}/") for entry in excludes):
        return True
    if root is None:
        return False
    # A dependency or build folder, only where a package manager writes one.
    for depth, part in enumerate(parts[:-1]):
        if part in MANIFEST_EXCLUDES:
            parent = root.joinpath(*parts[:depth])
            if any((parent / manifest).is_file() for manifest in MANIFESTS):
                return True
    return False


def files_under(root: Path, paths: Sequence[str], excludes: Sequence[str]) -> Iterable[Path]:
    for entry in paths:
        start = (root / entry).resolve()
        if not start.exists():
            raise InputError(f"path to scan not found: {entry}")
        if start != root and root not in start.parents:
            raise InputError(f"path to scan is outside the repository: {entry}")
        candidates = [start] if start.is_file() else sorted(start.rglob("*"))
        for candidate in candidates:
            if not candidate.is_file() or candidate.is_symlink():
                continue
            relative = candidate.relative_to(root)
            if excluded(relative, excludes, root):
                continue
            if candidate.suffix.lower() in BINARY_SUFFIXES:
                continue
            yield candidate


def scan(
    root: Path, paths: Sequence[str], excludes: Sequence[str], allowlist: Allowlist,
    scanned: set[str] | None = None,
) -> list[Hit]:
    """Every host outside the allowlist. ``scanned``, when given, receives the
    path of every file read, so a baseline judges only what this run saw."""
    hits: list[Hit] = []
    for path in files_under(root, paths, excludes):
        try:
            data = path.read_bytes()
        except OSError as error:
            print(f"warning: {path.relative_to(root).as_posix()}: not read: {error}", file=sys.stderr)
            continue
        if b"\x00" in data:
            # A NUL byte is what a binary has and no source file does (the
            # same test git uses): an archive under an unlisted suffix is not
            # read, so its bytes are never taken for hosts.
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            # Latin-1 maps every byte, so a legacy fixture is still read: the
            # hosts the patterns look for are ASCII in either encoding.
            text = data.decode("latin-1")
        relative = path.relative_to(root).as_posix()
        if scanned is not None:
            scanned.add(relative)
        for number, line in enumerate(text.splitlines(), 1):
            for host, column in hosts_in(line):
                if not allowlist.allows(host):
                    hits.append(Hit(relative, number, column, host, Allowlist.reason(host)))
    return hits


def read_baseline(path: Path) -> list[dict[str, str]]:
    """Reads the baseline file: the hosts a repository cannot rewrite.

    JSON, one object per entry, each with ``path``, ``literal`` and ``reason``.
    The key is the pair path + literal, never a line number, so an edit above
    it does not move the entry. The reason says why the literal cannot change
    — a digest or a snapshot computed from it, a value an outside source
    publishes, an identifier coupled to something else — and "not fixed yet"
    is not one of them.
    """
    if not path.is_file():
        raise InputError(f"baseline file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise InputError(f"{path}: not valid JSON: {error}") from error
    entries = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise InputError(f"{path}: expected a list of entries, or an object with \"entries\"")
    for number, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            raise InputError(f"{path}: entry {number} is not an object")
        for key in ("path", "literal", "reason"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise InputError(f"{path}: entry {number} needs a non-empty {key}")
    return entries


def apply_baseline(
    hits: Sequence[Hit], entries: Sequence[dict[str, str]], scanned: set[str] | None = None,
) -> tuple[list[Hit], list[str]]:
    """Removes the hits the baseline holds and reports the entries that match
    nothing. A baseline that keeps an entry whose literal has left the code is
    a baseline that only grows, so a stale entry fails the check. An entry for
    a file this run did not read (a hook that scans only the staged files) is
    not judged: ``scanned`` holds the paths to judge, None means all of them."""
    keys = {(entry["path"], entry["literal"]) for entry in entries}
    matched = {(hit.path, hit.host) for hit in hits} & keys
    remaining = [hit for hit in hits if (hit.path, hit.host) not in keys]
    stale = [
        f"{entry['path']}: {entry['literal']}: baseline entry matches nothing; remove it"
        for entry in entries
        if (entry["path"], entry["literal"]) not in matched
        and (scanned is None or entry["path"] in scanned)
    ]
    return remaining, stale


def write_summary(path: str, hits: Sequence[Hit], stale: Sequence[str]) -> None:
    """Appends the result to the job summary file, when the caller gave one.

    Twenty inline annotations spread over a diff; the table is what shows the
    whole of it in one place."""
    if not path:
        return
    lines = ["## Source domain check", ""]
    if hits:
        lines.append(f"{len(hits)} domain(s) outside the allowlist:")
        lines.append("")
        lines.append("| File | Line | Found | Use instead |")
        lines.append("| --- | --- | --- | --- |")
        lines += [f"| `{h.path}` | {h.line} | `{h.host}` | {h.suggestion} |" for h in hits]
        lines.append("")
        lines.append(
            "A domain the product really has to name goes in the allowlist file, with its "
            "reason. One that cannot be rewritten at all goes in the baseline file, with the "
            "reason it cannot."
        )
    if stale:
        lines.append("")
        lines.append(f"{len(stale)} baseline entry/entries match nothing any more:")
        lines.append("")
        lines += [f"- `{entry}`" for entry in stale]
    if not hits and not stale:
        lines.append("Every domain in the scanned files is in the allowlist.")
    with open(path, "a", encoding="utf-8") as summary:
        summary.write("\n".join(lines) + "\n")


def parse(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("--path", default=".")
    parser.add_argument("--allowlist-file", required=True)
    parser.add_argument("--baseline-file", default="")
    parser.add_argument("--scan-paths", default=".")
    parser.add_argument("--exclude-paths", default="")
    parser.add_argument("--allow-reserved", default="true")
    parser.add_argument("--allow-single-label", default="true")
    parser.add_argument("--allow-private-ip", default="true")
    parser.add_argument("--summary-file", default="")
    parser.add_argument("--format", choices=("github", "plain"), default="github")
    parser.add_argument("--dry-run", default="false")
    return parser.parse_args(argv)


def build(options: argparse.Namespace):
    root = Path(options.path).resolve()
    if not root.is_dir():
        raise InputError(f"path is not a directory: {options.path}")
    scan_paths = split_lines(options.scan_paths) or ["."]
    excludes = list(DEFAULT_EXCLUDES) + split_lines(options.exclude_paths)
    entries = read_allowlist(root / options.allowlist_file)
    baseline = read_baseline(root / options.baseline_file) if options.baseline_file else []
    allowlist = Allowlist(
        entries,
        reserved=boolean("allow-reserved", options.allow_reserved),
        single_label=boolean("allow-single-label", options.allow_single_label),
        private_ip=boolean("allow-private-ip", options.allow_private_ip),
    )
    return root, scan_paths, excludes, allowlist, baseline


def main(argv: Sequence[str]) -> int:
    options = parse(argv)
    try:
        root, scan_paths, excludes, allowlist, baseline = build(options)
    except InputError as error:
        die(str(error), options.format)
        return EXIT_INPUT

    if options.command == "plan":
        print(f"allowlist: {options.allowlist_file} ({len(allowlist.names) + len(allowlist.suffixes)} entries)")
        print(f"baseline: {options.baseline_file or 'none'} ({len(baseline)} entries)")
        print(f"scan: {' '.join(scan_paths)}")
        print(f"exclude: {' '.join(excludes)} ({' '.join(MANIFEST_EXCLUDES)} beside a package manifest)")
        print(
            "built-in: "
            f"reserved={str(allowlist.reserved).lower()} "
            f"single-label={str(allowlist.single_label).lower()} "
            f"private-ip={str(allowlist.private_ip).lower()}"
        )
        if boolean("dry-run", options.dry_run):
            print("dry run: the scan does not run")
        return 0

    scanned: set[str] = set()
    try:
        hits = scan(root, scan_paths, excludes, allowlist, scanned)
    except InputError as error:
        die(str(error), options.format)
        return EXIT_INPUT

    # A baseline entry is judged when this run read its file, or when the
    # file is gone: an entry for a deleted file is stale in any scan.
    judged = scanned | {entry["path"] for entry in baseline if not (root / entry["path"]).is_file()}
    hits, stale = apply_baseline(hits, baseline, judged)
    for hit in hits:
        print(hit.annotation() if options.format == "github" else hit.plain())
    for entry in stale:
        print(f"::error::{entry}" if options.format == "github" else entry)
    write_summary(options.summary_file, hits, stale)

    if hits or stale:
        print(
            f"{len(hits)} domain(s) outside the allowlist, {len(stale)} stale baseline entry/entries",
            file=sys.stderr,
        )
        return EXIT_FAILED
    print("every domain in the scanned files is in the allowlist")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
