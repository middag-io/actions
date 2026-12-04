<?php

declare(strict_types=1);

/**
 * Interactive project initializer for the ACME WordPress plugin boilerplate.
 *
 * Runs automatically after `composer create-project acme-io/wp-boilerplate
 * my-plugin` (wired as `post-create-project-cmd`), or by hand via
 * `composer init-plugin` when the boilerplate was cloned / "Use this template".
 *
 * It rewrites the boilerplate's six identity tokens across every tracked source
 * file, renames the main plugin file, and then DELETES ITSELF so the new project
 * carries no scaffolding residue. The OSS library dependencies
 * (`acme-io/framework`, `acme-io/wordpress`, `@acme-io/react`, and the
 * `Acme\Framework\*` / `Acme\WordPress\*` namespaces) are deliberately NOT
 * touched — the generated plugin keeps consuming them.
 *
 * Non-interactive safety: if STDIN is not a TTY and no `--answers=<file>` is
 * given, it prints a notice and no-ops (exit 0) so an unattended `composer
 * install` never hangs.
 *
 * Flags:
 *   --answers=<path>  Read answers from a JSON file instead of prompting
 *                     (keys: package, repo, slug, namespace, prefix, display,
 *                      author_name, author_email, author_uri, description,
 *                      minimal). Enables scripted/tested runs.
 *   --dry-run         Show what would change; write nothing, delete nothing.
 *   --keep-self       Do not delete bin/init.php or the composer scripts.
 *   --minimal         Strip the example domain (Widget/RemoteCatalog/OptionalVendor).
 */

const BOILERPLATE = [
    'package' => 'acme-io/wp-boilerplate',
    'repo_full' => 'acme-io/wp-plugin-acme-boilerplate',
    'repo_name' => 'wp-plugin-acme-boilerplate',
    'slug' => 'acme-boilerplate',
    'namespace' => 'Acme\\WpBoilerplate',
    'namespace_concat' => 'AcmeWpBoilerplate',
    'const_prefix' => 'ACME_BOILERPLATE',
