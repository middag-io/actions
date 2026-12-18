# github-source-domain-check

Fails when the source of a repository names a domain that its allowlist file does not hold: the host of a URL, or the domain of an e-mail address. Publishes and deletes nothing.

A composite action, `github-source-domain-check/action.yml`: it runs as a step of a job of the caller, after `actions/checkout`. It needs no toolchain of the project; it reads the files with the Python of the runner.

The component carries no list of its own and no name to look for. The repository declares what it may name, in one file, and everything else fails. A check written the other way round — a list of names to keep out — would have to spell those names out, and this repository is public.

## What it does

1. Validates the inputs before anything else: `path` is a directory, the allowlist file exists and holds at least one entry, each entry is one lower-case host or `*.suffix`, and each scanned path exists. A dry run stops after printing the plan.
2. Reads every text file under `scan-paths`, whatever its kind: code, tests, fixtures, documentation, configuration and comments alike. An address that identifies a running installation is as real in a docblock as in an assignment, so nothing is read differently because of where it sits.
3. Takes from each line the host of every URL (`scheme://host`, credentials and port dropped, an IPv6 literal unbracketed) and then the domain of every e-mail address in what is left.
4. Prints each host that the allowlist does not hold as `file:line: host: reason`, writes the same list to the job summary and fails when there is at least one.

A host passes when the allowlist file holds it, or when one of the three built-in classes accepts it. Each class is switched off with its own input, and each exists because its names cannot address a real installation:

| Class | Allows | Input |
| --- | --- | --- |
| reserved | the namespaces reserved for documentation and testing (RFC 2606, RFC 6761): `example.com`, `example.net`, `example.org` and their subdomains, and anything under `.example`, `.test`, `.invalid` or `.localhost`, plus `localhost` | `allow-reserved` |
| single-label | a host with no dot (`db`, `cache`, `x`): it is not a registered name | `allow-single-label` |
| private-ip | an IP literal no public host answers on: loopback, the RFC 1918 ranges, link-local, this-host and the RFC 5737 documentation ranges | `allow-private-ip` |

A public IP literal is not in the third class: it addresses a real machine, which is what the check is about.

## What it does not see

- **A host written without a scheme.** `portal.school.example` in prose is not read: a hostname and an ordinary dotted word cannot be told apart without guessing, and the guess costs more false hits than the rule is worth.
- **A name inside an allowed suffix.** `anything.localhost` passes, because `.localhost` passes. A repository that writes a real name as the first label of a reserved suffix keeps it.
- **Anything that is not a URL or an e-mail address.** An identifier, a table prefix, a project name or a person's name is not a host and is never read.
- **Excluded paths.** Installed dependencies and build output (`.git`, `node_modules`, `vendor`, `dist`, `build`, `coverage`), the lock files of a package manager (`package-lock.json`, `composer.lock`, `yarn.lock`, `pnpm-lock.yaml`) and whatever the caller adds in `exclude-paths`. A file with no readable text, and a symbolic link, are skipped too.

## The allowlist file

The file lives in the repository being checked, and the caller names it in `allowlist-file`. One entry a line, lower case; `#` starts the reason, which the file keeps next to the entry so that the next change knows why it is there.

```
# Domains this repository may name.
docs.vendor-one.com     # the documentation of a dependency
*.vendor-two.org        # every subdomain of the other dependency
198.51.100.9            # an address a guard test needs outside the private ranges
```

`*.suffix` covers the subdomains of a name, not the name itself. The entries of the built-in classes are never written here: a new example uses a reserved name instead.

Adding a domain is one line with its reason. Each dependency that brings a new domain asks for that line: this is the running cost of a check that works by allowlist, and it is the price of the check never naming what it keeps out.

## What it deletes

Nothing. The component writes no file besides the job summary.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `path` | `.` | Directory of the checkout to read, relative to the workspace. |
| `allowlist-file` | required | Allowlist file, relative to `path`. |
| `scan-paths` | `.` | Files and directories to read, relative to `path`, one a line. |
| `exclude-paths` | empty | Extra files and directories never read, one a line; a name matches at any depth. |
| `allow-reserved` | `true` | Allow the namespaces reserved for documentation and testing. |
| `allow-single-label` | `true` | Allow a host with no dot. |
| `allow-private-ip` | `true` | Allow an IP literal no public host answers on. |
| `dry-run` | `false` | Validate and print the plan only. |

## Variables and secrets

The action reads no variable and no secret.

## Permissions

The caller grants `contents: read` to the calling job. The component asks for nothing more.

## Use

```yaml
      - uses: actions/checkout@<sha> # v5.0.0
        with:
          persist-credentials: false
      - uses: <owner>/actions/github-source-domain-check@github-source-domain-check-v1
        with:
          allowlist-file: .domain-allowlist
          exclude-paths: |
            third-party-manifest.xml
```

## Running it outside CI

The same check, on a checkout, without a runner:

```bash
python3 -I github-source-domain-check/scripts/check.py run \
  --path=/path/to/repository \
  --allowlist-file=.domain-allowlist
```

It exits 0 when every host is allowed, 1 when one is not and 2 when an input is wrong.
