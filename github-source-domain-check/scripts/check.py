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
                ``.invalid`` or ``.localhost``, plus ``localhost`` itself;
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
import re
import sys
from pathlib import Path
from typing import Iterable, Sequence

# scheme://[user[:password]@]host[:port]
URL_HOST = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*)://(?:[^/\s'\"`<>@]*@)?([A-Za-z0-9._~%\[\]:-]+)")
EMAIL_DOMAIN = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
# A name ends in a letters-only label of two or more: that is what a domain
# looks like. It keeps out what the two patterns above also match and no one
# can reach: a scoped package with its version (``@scope/name@1.2.3``) and a
# dotted number.
DOMAIN_TAIL = re.compile(r"\.[a-z]{2,}$")

RESERVED_SUFFIXES = (
    ".example", ".test", ".invalid", ".localhost",
    ".example.com", ".example.net", ".example.org",
)
RESERVED_NAMES = ("example.com", "example.net", "example.org", "localhost")

# Paths a source scan never reads: installed dependencies, build output and
# the lock files a package manager writes are not the repository's own text.
# An entry matches a directory or a file of that name at any depth.
DEFAULT_EXCLUDES = (
    ".git", "node_modules", "vendor", "dist", "build", "coverage",
    "package-lock.json", "composer.lock", "yarn.lock", "pnpm-lock.yaml",
)

# Suffixes of files that hold no readable source.
BINARY_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".bmp", ".svgz",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".jar",
    ".pdf", ".mp4", ".mp3", ".mov", ".wasm", ".so", ".dylib", ".dll",
)

EXIT_FAILED = 1
EXIT_INPUT = 2


class InputError(Exception):
    """An input the caller must fix before the check can run."""


def die(message: str) -> None:
    print(f"::error::{message}", file=sys.stderr)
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
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.lower() != line:
            raise InputError(f"{path}:{number}: allowlist entry must be lower case: {line}")
        if " " in line:
            raise InputError(f"{path}:{number}: allowlist entry must be one host or *.suffix: {line}")
        entries.append(line)
    if not entries:
        raise InputError(f"{path}: allowlist file holds no entry")
    return entries


def normalise(host: str) -> str:
    """Lower-cases a host and drops the port, the brackets of an IPv6 literal
    and a trailing root dot. Returns an empty string for what is left over."""
    host = host.strip().lower().rstrip(".")
    if host.startswith("["):
        host = host.partition("]")[0][1:]
    elif host.count(":") == 1:
        host = host.partition(":")[0]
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

    def reason(self, host: str) -> str:
        if is_ip(host):
            return f"{host}: public IP literal, not in the allowlist"
        if "." not in host:
            return f"{host}: single-label host, not in the allowlist"
        return f"{host}: domain not in the allowlist"


def is_host(host: str) -> bool:
    """A single label, an IP literal, or a name that ends in a letters-only
    top-level label. Anything else is not a host this check can read."""
    if not host:
        return False
    if "." not in host:
        return True
    return bool(is_ip(host) or DOMAIN_TAIL.search(host))


def hosts_in(line: str) -> list[str]:
    """Every host of the line: the hosts of its URLs, then the domains of the
    e-mail addresses in what is left. A URL is blanked before the e-mail
    pattern runs, so the credentials of ``scheme://user:password@host`` are
    not read a second time as an address."""
    found = []
    rest = []
    end = 0
    for match in URL_HOST.finditer(line):
        found.append(match.group(1))
        rest.append(line[end:match.start()])
        end = match.end()
    rest.append(line[end:])
    found += [match.group(1) for match in EMAIL_DOMAIN.finditer(" ".join(rest))]
    return [host for host in (normalise(raw) for raw in found) if is_host(host)]


def excluded(relative: Path, excludes: Sequence[str]) -> bool:
    parts = relative.parts
    text = relative.as_posix()
    return any(entry in parts or text == entry or text.startswith(f"{entry}/") for entry in excludes)


def files_under(root: Path, paths: Sequence[str], excludes: Sequence[str]) -> Iterable[Path]:
    for entry in paths:
        start = (root / entry).resolve()
        if not start.exists():
            raise InputError(f"path to scan not found: {entry}")
        candidates = [start] if start.is_file() else sorted(start.rglob("*"))
        for candidate in candidates:
            if not candidate.is_file() or candidate.is_symlink():
                continue
            relative = candidate.relative_to(root)
            if excluded(relative, excludes):
                continue
            if candidate.suffix.lower() in BINARY_SUFFIXES:
                continue
            yield candidate


def scan(root: Path, paths: Sequence[str], excludes: Sequence[str], allowlist: Allowlist) -> list[str]:
    hits: list[str] = []
    for path in files_under(root, paths, excludes):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        relative = path.relative_to(root).as_posix()
        for number, line in enumerate(text.splitlines(), 1):
            for host in hosts_in(line):
                if not allowlist.allows(host):
                    hits.append(f"{relative}:{number}: {allowlist.reason(host)}")
    return hits


def write_summary(path: str, hits: Sequence[str]) -> None:
    """Appends the result to the job summary file, when the caller gave one."""
    if not path:
        return
    lines = ["## Source domain check", ""]
    if hits:
        lines.append(f"{len(hits)} domain(s) outside the allowlist:")
        lines.append("")
        lines += [f"- `{hit}`" for hit in hits]
        lines.append("")
        lines.append("Add the domain to the allowlist file with its reason, or use a reserved name.")
    else:
        lines.append("Every domain in the scanned files is in the allowlist.")
    with open(path, "a", encoding="utf-8") as summary:
        summary.write("\n".join(lines) + "\n")


def parse(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("--path", default=".")
    parser.add_argument("--allowlist-file", required=True)
    parser.add_argument("--scan-paths", default=".")
    parser.add_argument("--exclude-paths", default="")
    parser.add_argument("--allow-reserved", default="true")
    parser.add_argument("--allow-single-label", default="true")
    parser.add_argument("--allow-private-ip", default="true")
    parser.add_argument("--summary-file", default="")
    parser.add_argument("--dry-run", default="false")
    return parser.parse_args(argv)


def build(options: argparse.Namespace) -> tuple[Path, list[str], list[str], Allowlist]:
    root = Path(options.path).resolve()
    if not root.is_dir():
        raise InputError(f"path is not a directory: {options.path}")
    scan_paths = split_lines(options.scan_paths) or ["."]
    excludes = list(DEFAULT_EXCLUDES) + split_lines(options.exclude_paths)
    entries = read_allowlist(root / options.allowlist_file)
    allowlist = Allowlist(
        entries,
        reserved=boolean("allow-reserved", options.allow_reserved),
        single_label=boolean("allow-single-label", options.allow_single_label),
        private_ip=boolean("allow-private-ip", options.allow_private_ip),
    )
    return root, scan_paths, excludes, allowlist


def main(argv: Sequence[str]) -> int:
    options = parse(argv)
    try:
        root, scan_paths, excludes, allowlist = build(options)
    except InputError as error:
        die(str(error))
        return EXIT_INPUT

    if options.command == "plan":
        print(f"allowlist: {options.allowlist_file} ({len(allowlist.names) + len(allowlist.suffixes)} entries)")
        print(f"scan: {' '.join(scan_paths)}")
        print(f"exclude: {' '.join(excludes)}")
        print(
            "built-in: "
            f"reserved={str(allowlist.reserved).lower()} "
            f"single-label={str(allowlist.single_label).lower()} "
            f"private-ip={str(allowlist.private_ip).lower()}"
        )
        if boolean("dry-run", options.dry_run):
            print("dry run: the scan does not run")
        return 0

    try:
        hits = scan(root, scan_paths, excludes, allowlist)
    except InputError as error:
        die(str(error))
        return EXIT_INPUT

    for hit in hits:
        print(f"::error::{hit}")
    write_summary(options.summary_file, hits)
    if hits:
        print(f"{len(hits)} domain(s) outside the allowlist", file=sys.stderr)
        return EXIT_FAILED
    print("every domain in the scanned files is in the allowlist")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
