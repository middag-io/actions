#!/usr/bin/env bash
#
# Smoke test of the plugin on a real WordPress and a real MySQL or MariaDB.
#
# Usage: bin/wp-smoke.sh <wordpress-major> [target-dir]
#
# Downloads the newest patch release of the WordPress major (checksum
# verified), installs a fresh site on the database named by WORDPRESS_DB_HOST,
# WORDPRESS_DB_NAME, WORDPRESS_DB_USER and WORDPRESS_DB_PASSWORD, links this
# checkout into wp-content/plugins, then proves three things over HTTP against
# the PHP built-in server:
#   1. the plugin activates and creates its table;
#   2. the admin page answers with the Inertia mount node and the widget list
#      contract, and refuses a POST without the nonce;
#   3. a REST route answers (public read) and refuses an anonymous write;
#   4. a logged-in Subscriber is refused on REST and on the admin page.
#
# The database is installed from scratch: point it at a database used for
# nothing else. Needs php, curl, unzip and wp-cli (`wp`) on the PATH, and
# `composer install` already run in this checkout.

set -euo pipefail

die() {
    echo "wp-smoke: $*" >&2
