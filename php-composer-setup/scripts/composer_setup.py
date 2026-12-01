"""Checks the inputs, writes Composer credentials and installs dependencies.

Called by action.yml of the php-composer-setup component. Standard library
only; run as ``python3 -I``. Subcommands:

- ``check``: validates every input before any write and writes the plan
  (``auth-entries``, ``install-command``, ``platform-command``) to
  ``$GITHUB_OUTPUT``.
- ``auth``: merges the ``composer-auth`` entries, then the HTTP Basic and
  GitHub credentials, into the global Composer ``auth.json``. Values come from
  the environment, never from the command line.
- ``install``: removes ``config.platform.php`` from ``composer.json`` when
  asked, then runs ``composer install`` (or ``composer update`` for the
  highest dependency versions, or ``composer update --prefer-lowest
  --prefer-stable`` for the lowest ones, each with the ``--with`` arguments of
  update-with) in the working directory.
- ``cache-key``: writes the ``fallback`` part of the Composer cache key, for a
  working directory without ``composer.lock``: the SHA-256 of
  ``composer.json`` and the ISO week (UTC), so that the key renews when the
  requirements change and at least once a week.

Secrets are never printed. ``action.yml`` masks them before the ``auth``
subcommand runs, including each credential inside ``composer-auth``.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

PHP_VERSION_RE = re.compile(r"^(?:[0-9]+\.[0-9]+|latest|nightly|pre-installed)$")
PHP_EXTENSIONS_RE = re.compile(r"^[A-Za-z0-9_.:, -]*$")
COVERAGE_VALUES = ("none", "xdebug", "xdebug2", "pcov")
HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252}[A-Za-z0-9])?(?::[0-9]{1,5})?$")
USERNAME_RE = re.compile(r"^[^\s:]{1,256}$")
BOOLEAN_VALUES = ("true", "false")
GITHUB_HOST = "github.com"
AUTH_FILE_MODE = 0o600
MERGED_AUTH_KEYS = ("http-basic", "github-oauth")
COMPOSER_AUTH_ENTRY = "composer-auth"
DEPENDENCY_VERSIONS = ("locked", "highest", "lowest")
# One update-with item: <vendor>/<package>:<constraint>. The package name is a
# Composer name (https://getcomposer.org/doc/04-schema.md#name); each repeated
# group starts with a mandatory separator, so matching stays linear. The
# constraint is one token without spaces or commas.
UPDATE_WITH_NAME_RE = re.compile(
    r"[a-z0-9]+(?:[_.-][a-z0-9]+)*/[a-z0-9]+(?:(?:[_.]|-{1,2})[a-z0-9]+)*"
)
UPDATE_WITH_CONSTRAINT_RE = re.compile(r"[0-9A-Za-z.*~^<>=|@_-]+")
LOWEST_FLAGS = ("--prefer-lowest", "--prefer-stable")
PLATFORM_COMMAND = ("composer", "config", "--no-interaction", "--unset", "platform.php")


class InputError(ValueError):
    """An input is invalid; the message names the input."""


def parse_boolean(name, value):
    if value not in BOOLEAN_VALUES:
        raise InputError(f"{name} must be true or false, got {value!r}")
    return value == "true"


def check_working_directory(value, root):
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise InputError(f"working-directory must be a relative path inside the checkout, got {value!r}")
    directory = Path(root) / path
    if not directory.is_dir():
        raise InputError(f"working-directory {value!r} is not a directory")
    if not (directory / "composer.json").is_file():
        raise InputError(f"working-directory {value!r} has no composer.json")
    return directory


def check_http_basic(host, username, has_password, dry_run):
    if not host and not username:
        if has_password:
            raise InputError("http-basic-password is set but http-basic-host and http-basic-username are empty")
        return None
    if not host or not username:
        raise InputError("http-basic-host and http-basic-username go together; set both or neither")
    if not HOST_RE.match(host):
        raise InputError(f"http-basic-host must be a host name with an optional port, got {host!r}")
    if not USERNAME_RE.match(username):
        raise InputError("http-basic-username must be 1 to 256 characters without spaces or colons")
    if not has_password and not dry_run:
        raise InputError(
            "http-basic-password is empty: pass it from a secret, or set dry-run: true"
        )
    return host


def parse_dependency_versions(value):
    if value not in DEPENDENCY_VERSIONS:
        raise InputError(f"dependency-versions must be one of {', '.join(DEPENDENCY_VERSIONS)}, got {value!r}")
    return value


def parse_update_with(value, dependency_versions="locked"):
    """Parses update-with: <vendor>/<package>:<constraint> items separated by
    commas or new lines, one per package. Returns the items, in order."""
    items = [item.strip() for item in re.split(r"[,\n]", value) if item.strip()]
    if not items:
        return []
    if dependency_versions == "locked":
        raise InputError("update-with needs dependency-versions: highest or lowest (it only applies to composer update)")
    seen = set()
    for item in items:
        name, separator, constraint = item.partition(":")
        if not separator or not UPDATE_WITH_NAME_RE.fullmatch(name):
            raise InputError(f"update-with: {item!r} is not <vendor>/<package>:<constraint>")
        if not UPDATE_WITH_CONSTRAINT_RE.fullmatch(constraint):
            raise InputError(
                f"update-with: the constraint of {name} must be one token of letters, digits and . * ~ ^ < > = | @ _ -"
            )
        if name in seen:
            raise InputError(f"update-with names {name} twice")
        seen.add(name)
    return items


def install_command(no_dev, optimize_autoloader, dependency_versions="locked", update_with=()):
    """composer install (the lock file, when there is one), or composer
    update for the highest versions that the constraints and PHP allow, or
    for the lowest stable ones (never from composer.lock)."""
    verb = "install" if dependency_versions == "locked" else "update"
    command = ["composer", verb, "--no-interaction", "--prefer-dist"]
    if dependency_versions == "lowest":
        command.extend(LOWEST_FLAGS)
    for item in update_with:
        command.extend(["--with", item])
    if no_dev:
        command.append("--no-dev")
    if optimize_autoloader:
        command.append("--optimize-autoloader")
    return command


def auth_entries(http_basic_host, has_github_token, has_composer_auth=False):
    entries = []
    if has_composer_auth:
        entries.append(COMPOSER_AUTH_ENTRY)
    if http_basic_host:
        entries.append(f"http-basic:{http_basic_host}")
    if has_github_token:
        entries.append(f"github-oauth:{GITHUB_HOST}")
    return entries


def build_plan(args, root):
    """Validates every input. Returns the outputs of the check step."""
    if not PHP_VERSION_RE.match(args.php_version):
        raise InputError(f"php-version must look like 8.4, latest, nightly or pre-installed, got {args.php_version!r}")
    if not PHP_EXTENSIONS_RE.match(args.php_extensions):
        raise InputError("php-extensions holds characters other than letters, digits, '_', '.', ':', ',', '-' and spaces")
    if args.coverage not in COVERAGE_VALUES:
        raise InputError(f"coverage must be one of {', '.join(COVERAGE_VALUES)}, got {args.coverage!r}")
    dry_run = parse_boolean("dry-run", args.dry_run)
    install = parse_boolean("install", args.install)
    no_dev = parse_boolean("no-dev", args.no_dev)
    optimize = parse_boolean("optimize-autoloader", args.optimize_autoloader)
    has_password = parse_boolean("has-http-basic-password", args.has_http_basic_password)
    has_github_token = parse_boolean("has-github-token", args.has_github_token)
    has_composer_auth = parse_boolean("has-composer-auth", args.has_composer_auth)
    parse_boolean("cache", args.cache)
    dependency_versions = parse_dependency_versions(args.dependency_versions)
    unset_platform_php = parse_boolean("unset-platform-php", args.unset_platform_php)
    update_with = parse_update_with(args.update_with, dependency_versions)
    if not install and (dependency_versions != "locked" or unset_platform_php):
        raise InputError("dependency-versions: highest or lowest and unset-platform-php: true need install: true")
    check_working_directory(args.working_directory, root)
    host = check_http_basic(args.http_basic_host, args.http_basic_username, has_password, dry_run)
    command = install_command(no_dev, optimize, dependency_versions, update_with) if install else []
    return {
        "auth-entries": ",".join(auth_entries(host, has_github_token, has_composer_auth)),
        "install-command": " ".join(command),
        "platform-command": " ".join(PLATFORM_COMMAND) if unset_platform_php else "",
    }


def write_outputs(outputs):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in outputs.items():
            handle.write(f"{key}={value}\n")


def parse_composer_auth(value):
    """Parses the composer-auth input: a JSON object of JSON objects.

    Error messages give the position or the key, never the value.
    """
    if not value:
        return {}
    try:
        data = json.loads(value)
    except json.JSONDecodeError as error:
        raise InputError(
            f"composer-auth is not valid JSON (line {error.lineno}, column {error.colno})"
        ) from None
    if not isinstance(data, dict):
        raise InputError("composer-auth must be a JSON object in the COMPOSER_AUTH format")
    for key, entry in data.items():
        if not isinstance(entry, dict):
            raise InputError(f"the {key} entry of composer-auth is not a JSON object")
    return data


def merge_auth(existing, host, username, password, github_token, composer_auth=None):
    """Returns a new auth.json mapping; the existing one is left unchanged.

    Order, last wins for the same entry: the existing file, composer-auth,
    then http-basic-host and github-token.
    """
    merged = {key: dict(value) if isinstance(value, dict) else value for key, value in existing.items()}
    for key, entry in (composer_auth or {}).items():
        current = merged.get(key)
        merged[key] = {**(current if isinstance(current, dict) else {}), **entry}
    if host:
        merged["http-basic"] = {**merged.get("http-basic", {}), host: {"username": username, "password": password}}
    if github_token:
        merged["github-oauth"] = {**merged.get("github-oauth", {}), GITHUB_HOST: github_token}
    return merged


def read_auth_file(path, keys=MERGED_AUTH_KEYS):
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise InputError(f"the existing Composer auth.json is not valid JSON (line {error.lineno})") from None
    if not isinstance(data, dict):
        raise InputError("the existing Composer auth.json is not a JSON object")
    for key in keys:
        if key in data and not isinstance(data[key], dict):
            raise InputError(f"the {key} entry of the existing Composer auth.json is not a JSON object")
    return data


def write_auth_file(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, AUTH_FILE_MODE)
    # O_CREAT applies the mode only to a new file: a leftover temporary file
    # keeps its own mode, so set it before any credential is written.
    os.fchmod(descriptor, AUTH_FILE_MODE)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)


def composer_home():
    result = subprocess.run(
        ["composer", "config", "--global", "home"],
        check=True,
        capture_output=True,
        text=True,
    )
    home = result.stdout.strip()
    if not home:
        raise InputError("composer config --global home returned an empty path")
    return Path(home)


def run_auth(args):
    host = os.environ.get("HTTP_BASIC_HOST", "")
    username = os.environ.get("HTTP_BASIC_USERNAME", "")
    password = os.environ.get("HTTP_BASIC_PASSWORD", "")
    github_token = os.environ.get("COMPOSER_GITHUB_TOKEN", "")
    composer_auth_value = os.environ.get("COMPOSER_AUTH_INPUT", "")
    composer_auth = parse_composer_auth(composer_auth_value)
    if not host and not github_token and not composer_auth:
        print("No Composer credentials to configure.")
        return
    path = (Path(args.composer_home) if args.composer_home else composer_home()) / "auth.json"
    keys = tuple(dict.fromkeys(MERGED_AUTH_KEYS + tuple(composer_auth)))
    merged = merge_auth(read_auth_file(path, keys), host, username, password, github_token, composer_auth)
    write_auth_file(path, merged)
    entries = auth_entries(host, bool(github_token), bool(composer_auth))
    print(f"Configured Composer credentials: {', '.join(entries)}.")


def run_install(args):
    dependency_versions = parse_dependency_versions(args.dependency_versions)
    command = install_command(
        parse_boolean("no-dev", args.no_dev),
        parse_boolean("optimize-autoloader", args.optimize_autoloader),
        dependency_versions,
        parse_update_with(args.update_with, dependency_versions),
    )
    if parse_boolean("unset-platform-php", args.unset_platform_php):
        # Composer then resolves for the PHP of the job, not for the
        # config.platform.php of composer.json. The change stays in the
        # checkout of the job.
        print(f"Running: {' '.join(PLATFORM_COMMAND)}", flush=True)
        result = subprocess.run(list(PLATFORM_COMMAND), cwd=args.working_directory, check=False)
        if result.returncode != 0:
            return result.returncode
    print(f"Running: {' '.join(command)}", flush=True)
    return subprocess.run(command, cwd=args.working_directory, check=False).returncode


def run_check(args):
    outputs = build_plan(args, Path.cwd())
    mode = "Dry run: would" if args.dry_run == "true" else "Will"
    entries = outputs["auth-entries"] or "none"
    command = outputs["install-command"] or "no install"
    print(f"{mode} set up PHP {args.php_version} ({args.php_extensions or 'no extra extensions'}, coverage {args.coverage}).")
    print(f"{mode} configure Composer credentials: {entries}.")
    if outputs["platform-command"]:
        print(f"{mode} run in {args.working_directory}: {outputs['platform-command']}.")
    print(f"{mode} run in {args.working_directory}: {command}.")
    if outputs["install-command"] and args.cache == "true":
        print(
            f"{mode} restore and save the Composer download cache, keyed by {args.working_directory}/composer.lock"
            " (without it, by composer.json and the ISO week)."
        )
    write_outputs(outputs)


def cache_key_fallback(directory, today=None):
    """Part of the cache key used when there is no composer.lock: the
    SHA-256 of composer.json, then the ISO year and week (UTC) of today,
    as in ``date -u +%G-%V``."""
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    year, week, _ = today.isocalendar()
    digest = hashlib.sha256((Path(directory) / "composer.json").read_bytes()).hexdigest()
    return f"composer-json-{digest}-{year:04d}-{week:02d}"


def run_cache_key(args):
    directory = check_working_directory(args.working_directory, Path.cwd())
    fallback = cache_key_fallback(directory)
    print(f"Cache key part without composer.lock: {fallback}", flush=True)
    write_outputs({"fallback": fallback})


def parser():
    root = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = root.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--php-version", required=True)
    check.add_argument("--php-extensions", default="")
    check.add_argument("--coverage", default="none")
    check.add_argument("--working-directory", default=".")
    check.add_argument("--http-basic-host", default="")
    check.add_argument("--http-basic-username", default="")
    check.add_argument("--has-http-basic-password", default="false")
    check.add_argument("--has-github-token", default="false")
    check.add_argument("--has-composer-auth", default="false")
    check.add_argument("--cache", default="true")
    check.add_argument("--install", default="true")
    check.add_argument("--no-dev", default="false")
    check.add_argument("--optimize-autoloader", default="false")
    check.add_argument("--dependency-versions", default="locked")
    check.add_argument("--update-with", default="")
    check.add_argument("--unset-platform-php", default="false")
    check.add_argument("--dry-run", default="false")
    auth = commands.add_parser("auth")
    auth.add_argument("--composer-home", default="")
    install = commands.add_parser("install")
    install.add_argument("--working-directory", default=".")
    install.add_argument("--no-dev", default="false")
    install.add_argument("--optimize-autoloader", default="false")
    install.add_argument("--dependency-versions", default="locked")
    install.add_argument("--update-with", default="")
    install.add_argument("--unset-platform-php", default="false")
    cache_key = commands.add_parser("cache-key")
    cache_key.add_argument("--working-directory", default=".")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "check":
            run_check(args)
            return 0
        if args.command == "auth":
            run_auth(args)
            return 0
        if args.command == "cache-key":
            run_cache_key(args)
            return 0
        return run_install(args)
    except InputError as error:
        print(f"::error::{error}", flush=True)
        return 1
    except subprocess.CalledProcessError as error:
        print(f"::error::{error.cmd[0]} exited with {error.returncode}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
